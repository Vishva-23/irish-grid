"""Build, replay and export an all-island wind and settlement warehouse."""
import argparse
import csv
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

import feeds
from feeds import DUBLIN, ROOT, SAMPLE_DAY, utc


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect(path):
    db = sqlite3.connect(path, timeout=30, isolation_level="IMMEDIATE")
    db.row_factory = sqlite3.Row
    db.executescript((ROOT / "schema.sql").read_text())
    return db


def ingest(db, feed, resource, body, captured):
    digest = hashlib.sha256(body).hexdigest()
    captured = utc(captured)
    with db:
        db.execute("BEGIN IMMEDIATE")
        last = db.execute("""SELECT digest, captured_utc FROM bronze WHERE resource=?
                             ORDER BY captured_utc DESC, id DESC LIMIT 1""", (resource,)).fetchone()
        if last and last["digest"] == digest and last["captured_utc"] <= captured:
            return
        cursor = db.execute("""INSERT OR IGNORE INTO bronze(feed, resource, captured_utc, digest, payload)
                               VALUES (?, ?, ?, ?, ?)""", (feed, resource, captured, digest, body))
        if not cursor.rowcount:
            return
        raw_id = cursor.lastrowid
        problems = []
        expected = None
        rows = []
        try:
            if feed == "semo":
                stamp = Path(resource).stem.split("_")[-1]
                expected = datetime.strptime(stamp, "%Y%m%d%H%M").replace(tzinfo=UTC).isoformat()
                rows = [feeds.parse_price(body, expected)]
            elif feed == "eirgrid":
                rows = list(feeds.parse_wind(body, problems))
                if not rows and not problems:
                    problems.append((None, "no wind measurements"))
        except (ValueError, KeyError, TypeError, AttributeError, ET.ParseError) as error:
            problems.append((expected, str(error)))
        db.executemany("INSERT INTO silver VALUES (?, ?, ?, ?, ?)",
                       ((raw_id, *row) for row in rows))
        db.executemany("INSERT INTO quarantine VALUES (?, ?, ?)",
                       ((raw_id, *row) for row in problems))


def gold(db, day, as_of):
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    with db:
        slots = [midnight + timedelta(minutes=30 * i) for i in range(48)]
        db.executemany("INSERT OR IGNORE INTO dim_interval VALUES (?,?,?)", [
            (slot.isoformat(), (slot + timedelta(minutes=15)).isoformat(), day.isoformat())
            for slot in slots
        ])
    query = (ROOT / "gold.sql").read_text()
    return [dict(row) for row in db.execute(query, {"day": day.isoformat(), "as_of": utc(as_of)})]


def sync(db, day, refresh):
    def save(feed, url, body):
        ingest(db, feed, url, body, now())

    errors = []
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    # A UTC day can straddle two Dublin calendar dates during summer.
    for local in sorted({(midnight + timedelta(hours=h)).astimezone(DUBLIN).date() for h in (0, 23)}):
        url = feeds.wind_url(local)
        try:
            save("eirgrid", url, feeds.fetch(url))
        except OSError as error:
            errors.append(f"{url} {error}")
    try:
        for url, published in feeds.reports(day, save):
            loaded = db.execute("""SELECT 1 FROM bronze b JOIN silver s ON s.raw_id=b.id
                                   WHERE b.resource=? AND s.published_utc>=?""", (url, published))
            if not refresh and loaded.fetchone():
                continue
            try:
                save("semo", url, feeds.fetch(url))
            except OSError as error:
                errors.append(f"{url} {error}")
    except (OSError, KeyError, ValueError, TypeError) as error:
        errors.append(f"SEMO catalogue {error}")
    return errors


def export(rows, folder, mode, cutoff):
    folder.mkdir(exist_ok=True, parents=True)
    if folder.resolve() != ROOT:
        for asset in ("index.html", "style.css", "dashboard.js"):
            shutil.copyfile(ROOT / asset, folder / asset)
        # A standalone daily export never inherits the portfolio's dated examples.
        (folder / "history.js").write_text("window.gridHistory = [];\n", encoding="utf-8")
    for name in ("intervals.csv", "data.js"):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                         dir=folder, delete=False) as file:
            if name.endswith(".csv"):
                writer = csv.DictWriter(file, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            else:
                data = {"source": mode, "asOf": cutoff, "rows": rows}
                file.write("window.gridData = " + json.dumps(data, indent=2) + ";\n")
        os.replace(file.name, folder / name)


def run(db, day, mode, args):
    with db:
        run_id = db.execute("INSERT INTO runs(started_utc,day,status) VALUES (?,?,'running')",
                            (now(), day.isoformat())).lastrowid
    status, detail = "failed", ""
    try:
        errors = []
        if mode == "demo":
            # A fixed replay clock, deliberately after the delivery day.
            cutoff = "2026-12-21T13:00:00+00:00"
            for feed, resource, body in feeds.sample_files():
                ingest(db, feed, resource, body, cutoff)
        else:
            if mode == "sync":
                errors = sync(db, day, args.refresh)
            cutoff = now()
        if args.as_of:
            cutoff = utc(args.as_of)
        rows = gold(db, day, cutoff)
        matched = sum(row["gap_mw"] is not None and row["eur_mwh"] is not None for row in rows)
        detail = f"{matched}/48 matched. " + " | ".join(errors)
        print(day, detail)
        if errors:
            return False
        if not any(row["actual_mw"] is not None or row["eur_mwh"] is not None
                   or row["forecast_mw"] is not None for row in rows):
            detail = "No usable observations. Check quarantine and source availability."
            print(detail, file=sys.stderr)
            return False
        source = "Sample" if args.demo_db else "Warehouse"
        target = args.output or ROOT / "warehouse" / source / day.isoformat()
        export(rows, target, source, cutoff)
        status = "complete" if matched == 48 else "partial"
        return True
    except Exception as error:
        detail = str(error)
        raise
    finally:
        with db:
            db.execute("UPDATE runs SET status=?,detail=? WHERE id=?", (status, detail, run_id))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["demo", "sync", "replay", "watch"])
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--days", type=int, default=1, help="Consecutive UTC days starting at --day")
    parser.add_argument("--as-of", help="Replay cutoff, ISO 8601 (default UTC)")
    parser.add_argument("--refresh", action="store_true", help="Fetch even previously loaded price files")
    parser.add_argument("--output", type=Path, help="Single-day export directory")
    parser.add_argument("--demo-db", action="store_true", help="Replay the sample database")
    args = parser.parse_args()
    if args.days < 1 or (args.days != 1 and (args.output or args.mode != "sync")):
        parser.error("--days requires sync and separate default output directories")
    if args.mode in ("sync", "watch") and (args.demo_db or args.as_of):
        parser.error("Use replay for historical cutoffs and sample data")
    if args.mode in ("demo", "watch") and args.day:
        parser.error("Use sync or replay to specify a date")
    if args.mode == "watch" and args.output:
        parser.error("watch writes separate directories for yesterday and today")
    args.demo_db = args.demo_db or args.mode == "demo"
    store = ROOT / "warehouse"
    store.mkdir(exist_ok=True)
    db = connect(store / ("sample.db" if args.demo_db else "grid.db"))
    try:
        while True:
            yesterday = datetime.now(UTC).date() - timedelta(days=1)
            first = args.day or (date.fromisoformat(SAMPLE_DAY) if args.demo_db else yesterday)
            watching = args.mode == "watch"
            success = True
            for offset in range(2 if watching else args.days):
                ok = run(db, first + timedelta(days=offset), "sync" if watching else args.mode, args)
                success = success and ok
            if not watching:
                return 0 if success else 1
            time.sleep(900)
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
