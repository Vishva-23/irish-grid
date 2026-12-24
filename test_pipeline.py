import contextlib
import csv
import io
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pipeline

ROOT = Path(__file__).parent


class OperationsTests(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(pipeline.calendar_row(date(2026, 4, 6))[-1], "Easter Monday")
        self.assertEqual(pipeline.calendar_row(date(2030, 2, 1))[-1], "Saint Brigid's Day")
        self.assertEqual(pipeline.calendar_row(date(2026, 12, 20))[4:], (True, "Winter", None))

    def test_range(self):
        mode, days = pipeline.requested_days(["backfill", "2024-02-28", "2024-03-01"])
        self.assertEqual(mode, "backfill")
        self.assertEqual(days, [date(2024, 2, 28), date(2024, 2, 29), date(2024, 3, 1)])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pipeline.requested_days(["backfill", "2024-03-01", "2024-02-28"])

    def make_archive(self, path):
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.executescript("""
                create table dag_run(dag_id,run_id,data_interval_end);
                create table task_instance(dag_id,run_id,task_id,start_date,end_date,state,duration);
                insert into dag_run values ('irish_grid','a','2026-01-01 00:00:00');
                insert into task_instance values ('irish_grid','a','sync_yesterday',
                   '2026-01-01 00:01:00','2026-01-01 00:02:00','success',60);
            """)

    def test_archive_uses_interval_end(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "airflow.db"
            self.make_archive(path)
            original = path.read_bytes()
            archived = list(pipeline.legacy_runs(path))
            self.assertEqual(archived[0][1], date(2025, 12, 31))
            self.assertEqual(path.read_bytes(), original)

    def test_archive_interrupted_transaction(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "airflow.db"
            self.make_archive(path)
            # Simulate a scheduler killed after dirty pages spill to disk, before commit.
            subprocess.run([sys.executable, "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute('pragma journal_mode=delete')
db.execute('pragma cache_size=3')
db.execute('begin immediate')
db.execute("update task_instance set state='failed'")
db.execute('create table spill(data)')
db.execute('insert into spill values(zeroblob(524288))')
os._exit(0)
""", str(path)], check=True)
            before = {p.name: p.read_bytes() for p in path.parent.iterdir()}
            self.assertIn("airflow.db-journal", before)
            with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                    db.execute("SELECT 1 FROM sqlite_master WHERE name='task_instance'").fetchone()
            for attempt in range(2):
                archived = list(pipeline.legacy_runs(path))
                self.assertEqual([row[5] for row in archived], ["success"])
            self.assertEqual({p.name: p.read_bytes() for p in path.parent.iterdir()}, before)

    def test_archive_uncheckpointed_wal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "airflow.db"
            self.make_archive(path)
            subprocess.run([sys.executable, "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute('pragma journal_mode=wal')
db.execute('pragma wal_autocheckpoint=0')
db.execute("update task_instance set duration=123")
db.commit()
os._exit(0)
""", str(path)], check=True)
            before = {p.name: p.read_bytes() for p in path.parent.iterdir()}
            self.assertIn("airflow.db-wal", before)
            self.assertEqual([row[6] for row in pipeline.legacy_runs(path)], [123])
            self.assertEqual({p.name: p.read_bytes() for p in path.parent.iterdir()}, before)


def render_sql(path):
    # Substitute dbt relation names and PostgreSQL timestamp syntax for local SQLite checks.
    sql = re.sub(r"\{\{ source\('grid',\s*'(\w+)'\) \}\}", r"\1", path.read_text())
    sql = re.sub(r"\{\{ ref\('(\w+)'\) \}\}", r"\1", sql)
    sql = sql.replace("to_char(start_utc at time zone 'UTC', 'HH24:MI')", "substr(start_utc,12,5)")
    for part, fmt in (("hour", "%H"), ("minute", "%M")):
        sql = sql.replace(f"extract({part} from start_utc at time zone 'UTC')",
                          f"cast(strftime('{fmt}', start_utc) as integer)")
    return sql.replace("start_utc + interval '30 minutes' > snapshot_utc",
                       "datetime(start_utc,'+30 minutes') > datetime(snapshot_utc)")


class StarTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript((ROOT / "operations.sql").read_text().replace("public.", ""))
        day, *attributes = pipeline.calendar_row(date(2026, 12, 20))
        db.execute("insert into calendar values (?,?,?,?,?,?,?)", (day.isoformat(), *attributes))
        db.execute("""create table intervals(dataset,delivery_day,snapshot_utc,start_utc,
                   actual_mw real,forecast_mw real,gap_mw real,eur_mwh real,
                   price_status,forecast_basis,ramp_mw,trailing_price)""")
        with (ROOT / "intervals.csv").open() as file:
            rows = list(csv.DictReader(file))
        for dataset in ("Sample", "Warehouse"):
            for row in rows:
                values = [row[k] or None for k in ("start_utc", "actual_mw", "forecast_mw",
                                                   "gap_mw", "eur_mwh", "price_status", "forecast_basis")]
                db.execute("insert into intervals values (?,?,?,?,?,?,?,?,?,?,null,null)",
                           (dataset, "2026-12-20", "2026-12-21T13:00:00+00:00", *values))
        for path in (ROOT / "dbt/models").glob("*.sql"):
            db.execute(f"create view {path.stem} as {render_sql(path)}")

    def test_star_isolation_and_totals(self):
        for path in (ROOT / "dbt/tests").glob("*.sql"):
            self.assertEqual(self.db.execute(render_sql(path)).fetchall(), [], path.name)
        totals = self.db.execute("""select periods,matched,empty_reports,largest_shortfall_mw,
                                     peak_eur_mwh from daily_market""").fetchall()
        self.assertEqual(totals, [(48,44,2,1199,479.15)] * 2)
        self.assertEqual(self.db.execute("select count(*) from dim_time").fetchone()[0], 48)
        self.assertEqual(self.db.execute("""select closed_periods,closed_matches,
            round(below_forecast_eur_mwh,2), round(at_or_above_forecast_eur_mwh,2)
            from daily_market where dataset='Sample'""").fetchone(), (48,44,66.44,227.39))

    def test_future_and_open_period(self):
        self.db.execute("""update intervals set snapshot_utc='2026-12-20T08:15:00+00:00'
                           where dataset='Warehouse'""")
        statuses = self.db.execute("""select time_key,quality_status from fact_data_quality
            where source_key='semo' and dataset='Warehouse' and time_key in ('08:00','08:30')
            order by time_key""").fetchall()
        self.assertEqual(statuses, [("08:00", "in progress"), ("08:30", "future")])
        self.assertEqual(self.db.execute("""select closed_periods,closed_matches
            from daily_market where dataset='Warehouse'""").fetchone(), (16,16))
