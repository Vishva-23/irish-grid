"""Irish Grid local readiness check. Add --finish to upgrade and catch up recent days."""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent
SERVICES = {"pipeline", "postgres", "monitor", "airflow-db"}
MODELS = {"dim_date", "dim_time", "dim_region", "dim_source", "fact_wind_generation",
          "fact_market_price", "fact_pipeline_run", "fact_data_quality", "daily_market"}
REPORT = []


def note(message):
    print(message, flush=True)
    REPORT.append(message)


def command(*args, capture=True, timeout=90):
    # Always use argument vectors. Never print environment variables or Docker inspect output.
    result = subprocess.run(args, stdout=subprocess.PIPE if capture else None,
                            text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args[:3])} exited with code {result.returncode}. See terminal output.")
    return (result.stdout or "").strip()


def compose(*args, **kwargs):
    return command("docker", "compose", *args, **kwargs)


def query(sql, metadata=False):
    service, db = ("airflow-db", "airflow") if metadata else ("postgres", "grid")
    sql = "SELECT coalesce(json_agg(t), '[]'::json) FROM (" + sql + ") t"
    result = compose("exec", "-T", service, "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
                     "-U", db, "-d", db, "-c", sql)
    return json.loads(result)


def running():
    services = set(compose("ps", "--status", "running", "--services").splitlines())
    note("Running services: " + (", ".join(sorted(services)) or "none"))
    return services


def models():
    views = {r["table_name"] for r in query(
        "SELECT table_name FROM information_schema.views WHERE table_schema='analytics'")}
    if not query("""SELECT 1 FROM information_schema.columns WHERE table_schema='analytics'
                    AND table_name='daily_market' AND column_name='closed_matches'"""):
        views.discard("daily_market")
    return views


def coverage(start, today):
    # Count missing data against elapsed half-hours only. Allow time for SEMO publication.
    return query(f"""
        SELECT delivery_day AS day, count(*) AS periods,
               count(DISTINCT start_utc) AS unique_periods,
               count(*) FILTER (WHERE closed) AS closed,
               count(*) FILTER (WHERE closed AND gap_mw IS NOT NULL AND eur_mwh IS NOT NULL) AS matched,
               count(*) FILTER (WHERE closed AND gap_mw IS NULL) AS wind_gaps,
               count(*) FILTER (WHERE closed AND price_status = 'empty report') AS empty_reports,
               count(*) FILTER (WHERE closed AND eur_mwh IS NULL) AS missing_prices,
               count(*) FILTER (WHERE start_utc <= now() - interval '90 minutes'
                    AND (gap_mw IS NULL OR eur_mwh IS NULL)) AS older_gaps,
               max(start_utc) FILTER (WHERE eur_mwh IS NOT NULL) AS newest_price,
               max(snapshot_utc) AS snapshot,
               floor(extract(epoch FROM (now() - max(snapshot_utc))) / 60) AS age_min
        FROM (SELECT *, start_utc + interval '30 minutes' <= now() AS closed
              FROM public.intervals WHERE dataset='Warehouse'
              AND delivery_day BETWEEN DATE '{start}' AND DATE '{today}') i
        GROUP BY delivery_day ORDER BY delivery_day
    """)


def reason(row, day, today):
    if not row:
        return "absent"
    if row["periods"] != 48 or row["unique_periods"] != 48:
        return "calendar mismatch"
    if day == today and row["age_min"] > 35:
        return "stale snapshot"
    if row["older_gaps"]:
        return "unmatched periods at least 90 minutes from start"
    if day < today and row["matched"] < 48:
        return "incomplete previous day"
    if day == today and row["closed"] >= 3 and row["matched"] == 0:
        return "no live matches"
    return ""


def daily_status(days):
    today = days[-1]
    records = {r["day"]: r for r in coverage(days[0], today)}
    retry = []
    for day in days:
        row = records.get(day.isoformat())
        problem = reason(row, day, today)
        if problem:
            retry.append(day)
        if not row:
            note(f"{day} | missing day")
            continue
        note(f"{day} | matched {row['matched']}/{row['closed']} closed | "
             f"missing prices {row['missing_prices']} (empty {row['empty_reports']}) | "
             f"wind gaps {row['wind_gaps']} | last priced start {row['newest_price']} | "
             f"snapshot {row['snapshot']} | {problem or 'current'}")
    return retry


def scheduler(wait_for_first=False):
    issues = []
    try:
        # Fixed loopback endpoint. Ignore system proxies and reject HTTP redirects.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open("http://127.0.0.1:18080/health", timeout=10) as response:
            data = json.load(response)
        for key in ("scheduler", "metadatabase"):
            status = data.get(key, {}).get("status")
            note(f"Airflow {key}: {status}")
            if status != "healthy":
                issues.append(key + " unhealthy")
    except (OSError, ValueError):
        issues.append("Airflow health endpoint unavailable")
    sql = """
        SELECT state, start_date, end_date,
               extract(epoch FROM (now()-end_date))/60 AS minutes_ago
        FROM dag_run WHERE dag_id='irish_grid' AND run_type='scheduled'
        ORDER BY execution_date DESC LIMIT 5
    """
    runs = query(sql, metadata=True)
    if wait_for_first and not issues:
        deadline = time.monotonic() + 18 * 60
        if not runs or runs[0]["state"] in ("running", "queued"):
            note("Waiting up to 18 minutes for the first scheduled Airflow run.")
        while (not runs or runs[0]["state"] in ("running", "queued")) and time.monotonic() < deadline:
            time.sleep(20)
            runs = query(sql, metadata=True)
    for run in runs:
        note(f"Airflow scheduled | {run['start_date']} to {run['end_date']} | {run['state']}")
    if not any(r["state"] == "success" and r["minutes_ago"] is not None
               and 0 <= r["minutes_ago"] <= 35 for r in runs):
        issues.append("No successful scheduled run in the last 35 minutes. After a fresh upgrade allow one 15-minute cycle.")
    if runs and runs[0]["state"] == "failed":
        issues.append("Latest scheduled run failed")
    return issues


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def verify_star():
    result = query("""
        WITH expected AS (
            SELECT dataset, delivery_day AS day, count(*) AS periods,
                   count(*) FILTER (WHERE gap_mw IS NOT NULL AND eur_mwh IS NOT NULL) AS matched,
                   count(*) FILTER (WHERE price_status='empty report') AS empty_reports
            FROM public.intervals GROUP BY dataset, delivery_day
        )
        SELECT e.dataset, e.day FROM expected e
        FULL JOIN analytics.daily_market m ON e.dataset=m.dataset AND e.day=m.delivery_day
        WHERE (e.periods,e.matched,e.empty_reports) IS DISTINCT FROM
              (m.periods,m.matched,m.empty_reports)
    """)
    sample = query("""SELECT periods, matched, empty_reports FROM analytics.daily_market
                      WHERE dataset='Sample' AND delivery_day=DATE '2026-12-20'""")
    note(f"Warehouse vs daily mart mismatches: {len(result)}")
    note("Sample totals: " + json.dumps(sample))
    legacy = query("""SELECT count(*) AS tasks FROM analytics.fact_pipeline_run
                      WHERE trigger_type='legacy'""")
    note(f"Legacy Airflow task summaries in PostgreSQL: {legacy[0]['tasks']}")
    issues = ["Daily mart differs from source"] if result else []
    if sample != [{"periods": 48, "matched": 44, "empty_reports": 2}]:
        issues.append("Sample does not match the recorded 48/44/2 benchmark")
    for r in query("""SELECT started_utc, date_key, task_name, status, stage, matched
                      FROM analytics.fact_pipeline_run ORDER BY started_utc DESC LIMIT 6"""):
        note("Task | " + json.dumps(r))
    return issues


def check(finish):
    note("UTC check " + datetime.now(timezone.utc).isoformat(timespec="seconds"))
    try:
        version = command("docker", "info", "--format", "{{.ServerVersion}}")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise RuntimeError("Docker engine inaccessible. Check Docker Desktop and run from a "
                           "PowerShell session with access to the Linux engine.") from error
    note("Docker engine " + version)
    if not Path(".env").exists() and not os.getenv("GRID_PASSWORD"):
        raise RuntimeError("Restore the project's existing .env file before starting the database.")
    compose("config", "--quiet")
    services = running()
    views = models() if "postgres" in services else set()
    upgrading = finish and (not SERVICES.issubset(services) or not MODELS.issubset(views))
    if upgrading:
        if not SERVICES.issubset(set(compose("config", "--services").splitlines())):
            raise RuntimeError("The selected directory lacks the Phase 2 Compose services.")
        if not Path("upgrade.ps1").is_file():
            raise RuntimeError("Phase 2 upgrade.ps1 is missing from this directory.")
        # Do not stop a running job in the earlier installation.
        if "pipeline" in services:
            for attempt in range(10):
                active = compose("exec", "-T", "pipeline", "airflow", "dags", "list-runs",
                                 "-d", "irish_grid", "--state", "running", "--output", "json")
                if '"running"' not in active:
                    break
                note("Letting the existing Airflow job finish before upgrade.")
                time.sleep(20)
            else:
                raise RuntimeError("A scheduled run is still active. Retry after it completes.")
        note("Starting the existing Phase 2 upgrade. Follow local password prompts.")
        command("powershell.exe", "-NoProfile", "-File", str(Path("upgrade.ps1").resolve()),
                capture=False, timeout=None)
        services = running()
        views = models()
    note("Analytics views present: " + ", ".join(sorted(views & MODELS)))
    if "postgres" not in services:
        raise RuntimeError("Warehouse is offline.")
    today = datetime.now(timezone.utc).date()
    days = [today - timedelta(days=i) for i in (2, 1, 0)]
    retry = daily_status(days)
    if SERVICES - services or MODELS - views:
        raise RuntimeError("Missing: " + ", ".join(sorted((SERVICES - services) | (MODELS - views))))
    issues = []
    if finish:
        for day in retry:
            note(f"Refreshing {day} via the existing ingestion, Spark and dbt pipeline.")
            try:
                compose("exec", "-T", "pipeline", "bash", "/opt/grid/run.sh", "sync",
                        day.isoformat(), capture=False, timeout=1800)
            except (RuntimeError, subprocess.TimeoutExpired):
                issues.append(f"Refresh failed or timed out for {day}. Review its task output.")
        if retry:
            retry = daily_status(days)
    issues.extend(scheduler(wait_for_first=upgrading))
    if upgrading:
        retry = daily_status(days)
    issues.extend("Review unresolved coverage for " + d.isoformat() for d in retry)
    issues.extend(verify_star())
    if finish:
        # Keep the container's record IDs separate from the Windows SQLite captures.
        from publish import parse_snapshot
        from review import build
        exports = []
        for day in reversed(days):
            path = f"/opt/grid/warehouse/Warehouse/{day}/data.js"
            try:
                content = compose("exec", "-T", "pipeline", "cat", path)
                exports.append(parse_snapshot("Warehouse", day.isoformat(), content))
            except (RuntimeError, ValueError, KeyError) as error:
                issues.append(f"{day} snapshot unavailable: {error}")
        if exports:
            folder = Path("warehouse/docker-review")
            build(folder, exports)
            note("Docker dashboard: " + str((folder / "index.html").resolve()))
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--finish", action="store_true", help="Allow upgrade and per-day refresh")
    parser.add_argument("--delta", action="store_true", help="Sync verified Docker exports to local Delta Lake")
    parser.add_argument("--project", type=Path, help="Local irish-grid directory")
    args = parser.parse_args()
    if args.delta and not args.finish:
        parser.error("--delta requires --finish to collect fresh exports")
    root = args.project or (Path.cwd() if Path("grid.py").exists() else DEFAULT)
    if not all((root / name).is_file() for name in ("grid.py", "compose.yaml", "publish.py")):
        sys.exit("Open PowerShell in your irish-grid folder or specify --project PATH.")
    os.chdir(root)
    REPORT.clear()
    report = Path("warehouse/grid-status.txt")
    report.parent.mkdir(exist_ok=True)
    try:
        issues = check(args.finish)
        if args.delta and not issues:
            interpreter = Path("warehouse/delta-env") / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            python = str(interpreter.resolve()) if interpreter.is_file() else sys.executable
            note("Delta sync " + command(python, "lakehouse.py", "sync", timeout=300))
        elif args.delta:
            note("Delta sync skipped because the upstream checks need review.")
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        issues = [str(error)]
    for issue in issues:
        note("REVIEW | " + issue)
    note("STATUS: REVIEW" if issues else "STATUS: VERIFIED")
    report.write_text("\n".join(REPORT) + "\n", encoding="utf-8")
    print("Report:", report.resolve())
    return int(bool(issues))


if __name__ == "__main__":
    sys.exit(main())
