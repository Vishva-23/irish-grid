"""Inspect saved warehouse snapshots without modifying captures or contacting the feeds."""
import argparse
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta

import grid
import publish


def summary(snapshot):
    cutoff = datetime.fromisoformat(snapshot["asOf"])
    closed = [r for r in snapshot["rows"]
              if datetime.fromisoformat(r["start_utc"]) + timedelta(minutes=30) <= cutoff]
    pairs = [r for r in closed if r["gap_mw"] is not None and r["eur_mwh"] is not None]
    return (len(closed), len(pairs), sum(r["forecast_basis"] == "pre-delivery" for r in pairs),
            sum(r["eur_mwh"] is None for r in closed), sum(r["gap_mw"] is None for r in closed))


def write_history(folder, snapshots):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                     dir=folder, delete=False) as file:
        file.write("window.gridHistory = [\n")
        for i, snapshot in enumerate(snapshots):
            if i:
                file.write(",\n")
            file.write(json.dumps(snapshot, indent=2))
        file.write("\n];\n")
    os.replace(file.name, folder / "history.js")


def build(folder, snapshots):
    first, *others = snapshots
    grid.export(first["rows"], folder, first["source"], first["asOf"])
    write_history(folder, others)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true", help="Build warehouse/review, latest day first")
    args = parser.parse_args()
    store = grid.ROOT / "warehouse"
    database = store / "grid.db"
    if database.exists():
        db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        try:
            latest = db.execute("SELECT started_utc, day, status, detail FROM runs ORDER BY id DESC LIMIT 1").fetchone()
            if latest:
                print("Last local attempt:", *latest)
        finally:
            db.close()
    files = sorted((store / "Warehouse").glob("????-??-??/data.js"), reverse=True)
    if not files:
        parser.exit(1, "No local warehouse exports. Run python grid.py sync first.\n")
    snapshots = []
    print("UTC day      Closed  Matched  Pre-delivery  Missing price  Wind gaps  Snapshot UTC")
    for path in files:
        day = path.parent.name
        snapshot = publish.read_snapshot("Warehouse", day)
        closed, matched, early, missing, gaps = summary(snapshot)
        print(f"{day}  {closed:6}  {matched:7}  {early:12}  {missing:13}  {gaps:9}  {snapshot['asOf']}")
        snapshots.append(snapshot)
    if args.build:
        folder = store / "review"
        build(folder, snapshots)
        print(folder / "index.html")


if __name__ == "__main__":
    main()
