"""Serialise one UTC day per writer and audit ingestion, Spark, publication and dbt."""
import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import publish
from feeds import SAMPLE_DAY

ROOT = Path(__file__).resolve().parent


def calendar_row(day):
    from dateutil.easter import easter

    year = day.year

    def monday(month, first=1):
        start = date(year, month, first)
        return start + timedelta(days=(-start.weekday()) % 7)

    holidays = {
        date(year, 1, 1): "New Year's Day",
        date(year, 3, 17): "Saint Patrick's Day",
        easter(year) + timedelta(days=1): "Easter Monday",
        monday(5): "May holiday",
        monday(6): "June holiday",
        monday(8): "August holiday",
        monday(10, 25): "October holiday",
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "Saint Stephen's Day",
    }
    if year >= 2023:
        feb = date(year, 2, 1)
        holidays[feb if feb.weekday() == 4 else monday(2)] = "Saint Brigid's Day"
    season = ("Winter", "Spring", "Summer", "Autumn")[day.month % 12 // 3]
    return (day, year, day.month, day.strftime("%A"), day.weekday() >= 5, season, holidays.get(day))


def legacy_runs(path):
    """Recover a private copy of the stopped SQLite scheduler's metadata."""
    if not path.is_file():
        return
    # SQLite can need a write even for the first SELECT after an interrupted
    # transaction. Copy the journal/WAL with the database and let SQLite rebuild
    # its transient shared-memory index. Never open the original with SQLite.
    with tempfile.TemporaryDirectory(prefix="grid-airflow-") as folder:
        snapshot = Path(folder) / path.name
        shutil.copyfile(path, snapshot)
        for suffix in ("-journal", "-wal"):
            sidecar = path.with_name(path.name + suffix)
            if sidecar.is_file():
                shutil.copyfile(sidecar, snapshot.with_name(sidecar.name))
        with closing(sqlite3.connect(snapshot)) as db:
            yield from read_legacy_tasks(db)


def read_legacy_tasks(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='task_instance'").fetchone():
        return
    for run, task, end, started, finished, state, duration in db.execute("""
        SELECT t.run_id, t.task_id, d.data_interval_end, t.start_date, t.end_date, t.state, t.duration
        FROM task_instance t JOIN dag_run d USING (dag_id, run_id)
        WHERE t.dag_id='irish_grid' AND t.task_id IN ('sync_today','sync_yesterday')
          AND d.data_interval_end IS NOT NULL AND t.start_date IS NOT NULL
    """):
        day = datetime.fromisoformat(end).date() - timedelta(days=int(task == "sync_yesterday"))
        yield (f"sqlite:{run}:{task}", day, task, started, finished, state or "unknown", duration)


def prepare(cursor, days):
    cursor.execute((ROOT / "operations.sql").read_text())
    cursor.execute("SELECT to_regclass('public.intervals')")
    dates = set(days)
    if cursor.fetchone()[0]:
        cursor.execute("SELECT DISTINCT delivery_day FROM public.intervals")
        dates.update(row[0] for row in cursor)
    cursor.execute("SELECT 1 FROM public.pipeline_runs WHERE trigger_type='legacy' LIMIT 1")
    history = [] if cursor.fetchone() else list(legacy_runs(Path("/opt/airflow/airflow.db")))
    dates.update(row[1] for row in history)
    cursor.execute("SELECT delivery_day FROM public.calendar")
    dates.difference_update(row[0] for row in cursor)
    cursor.executemany("""INSERT INTO public.calendar VALUES (%s,%s,%s,%s,%s,%s,%s)
                          ON CONFLICT DO NOTHING""", [calendar_row(day) for day in sorted(dates)])
    cursor.executemany("""INSERT INTO public.pipeline_runs
        (run_key,dataset,delivery_day,trigger_type,task_name,started_utc,finished_utc,status,stage,duration_seconds)
        VALUES (%s,'Warehouse',%s,'legacy',%s,%s,%s,%s,'airflow',%s)
        ON CONFLICT DO NOTHING""", history)
    if history:
        print(f"Recovered {len(history)} task summaries from the legacy Airflow snapshot.", flush=True)


def run_day(db, mode, day):
    # The lock covers shared captures and dbt view replacement across CLI and Airflow processes.
    key = uuid4().hex
    dataset = "Sample" if mode == "demo" else "Warehouse"
    task = os.environ.get("AIRFLOW_CTX_TASK_ID", mode)
    trigger = "airflow" if "AIRFLOW_CTX_DAG_ID" in os.environ else mode
    with db.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(8137291)")
        try:
            with db:
                prepare(cur, [day])
                cur.execute("""INSERT INTO public.pipeline_runs
                    (run_key,dataset,delivery_day,trigger_type,task_name,started_utc,status,stage)
                    VALUES (%s,%s,%s,%s,%s,clock_timestamp(),'running','ingest')""",
                            (key, dataset, day, trigger, task))
            started = time.monotonic()
            stage, status, matched = "ingest", "failed", None
            try:
                label = day.isoformat()
                command = ["demo"] if mode == "demo" else ["sync", "--day", label]
                subprocess.run([sys.executable, "grid.py", *command], cwd=ROOT, check=True)
                stage = "spark"
                snapshot = publish.read_snapshot(dataset, label)
                matched = sum(r["gap_mw"] is not None and r["eur_mwh"] is not None
                              for r in snapshot["rows"])
                rows = publish.enrich(snapshot["rows"])
                stage = "publish"
                publish.publish(dataset, label, snapshot, rows)
                stage = "dbt"
                subprocess.run([str(ROOT / "runtime/bin/dbt"), "build", "--project-dir", "dbt",
                                "--profiles-dir", "dbt"], cwd=ROOT, check=True)
                status, stage = "success", "complete"
            finally:
                with db:
                    cur.execute("""UPDATE public.pipeline_runs SET finished_utc=clock_timestamp(),
                        status=%s, stage=%s, matched=%s, duration_seconds=%s WHERE run_key=%s""",
                                (status, stage, matched, round(time.monotonic() - started, 3), key))
        finally:
            cur.execute("SELECT pg_advisory_unlock(8137291)")
            db.commit()


def requested_days(argv):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("demo")
    commands.add_parser("sync").add_argument("start", type=date.fromisoformat)
    backfill = commands.add_parser("backfill")
    backfill.add_argument("start", type=date.fromisoformat)
    backfill.add_argument("end", type=date.fromisoformat)
    args = parser.parse_args(argv)
    start = getattr(args, "start", date.fromisoformat(SAMPLE_DAY))
    end = getattr(args, "end", start)
    if args.mode == "backfill" and (end < start or end > datetime.now(timezone.utc).date()):
        parser.error("Backfill requires ordered dates through today UTC")
    return args.mode, [start + timedelta(days=i) for i in range((end - start).days + 1)]


def main():
    import psycopg2

    mode, days = requested_days(sys.argv[1:])
    db = psycopg2.connect(host="postgres", dbname="grid", user="grid",
                          password=os.environ["GRID_PASSWORD"], options="-c timezone=UTC")
    failed = []
    try:
        for day in days:
            try:
                run_day(db, mode, day)
            except subprocess.CalledProcessError as error:
                if mode != "backfill":
                    raise
                print(day, error, file=sys.stderr)
                failed.append(day.isoformat())
    finally:
        db.close()
    if failed:
        sys.exit("Retry failed days with sync: " + ", ".join(failed))


if __name__ == "__main__":
    main()
