"""Local Delta Lake for Irish Grid. The Docker snapshot directory is read-only input."""
import argparse
import json
import math
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "warehouse" / "delta"
TABLE = STORE / "intervals"
KEY = "t.dataset = s.dataset AND t.start_utc = s.start_utc"
WINDOWS = ("ramp_mw", "trailing_price")


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.utcoffset() != timedelta(0):
        raise ValueError(f"Expected UTC timestamp: {value}")
    return dt


def validated_rows(snapshot):
    """Apply the warehouse contracts before opening a table for writing."""
    rows = snapshot["rows"]
    if snapshot["source"] != "Warehouse" or len(rows) != 48:
        raise ValueError("Expected 48 Warehouse rows. Sample data is not accepted.")
    cutoff = timestamp(snapshot["asOf"])
    day = timestamp(rows[0]["start_utc"]).date()
    midnight = datetime.combine(day, datetime.min.time(), timezone.utc)
    result = []
    for i, row in enumerate(rows):
        start = timestamp(row["start_utc"])
        if start != midnight + timedelta(minutes=30*i):
            raise ValueError("Incomplete, unordered or duplicate UTC interval")
        actual, forecast, gap, price = (row[k] for k in ("actual_mw", "forecast_mw", "gap_mw", "eur_mwh"))
        for value in (actual, forecast, gap, price):
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError("Non-finite or non-numeric measure")
        if any(v is not None and v < 0 for v in (actual, forecast)):
            raise ValueError("Negative wind generation")
        if ((actual is None or forecast is None) != (gap is None)
                or (gap is not None and abs(forecast - actual - gap) > 0.002)):
            raise ValueError("Inconsistent wind gap")
        if (row["price_status"] == "received") != (price is not None):
            raise ValueError("Inconsistent price status")
        basis = row["forecast_basis"]
        if basis not in ("missing", "pre-delivery", "retrospective") or (basis == "missing") != (forecast is None):
            raise ValueError("Inconsistent forecast basis")
        if basis == "pre-delivery" and timestamp(row["forecast_seen_utc"]) >= start:
            raise ValueError("Forecast was not captured before delivery")
        for field in ("actual_seen_utc", "forecast_seen_utc", "price_seen_utc"):
            if row[field] and timestamp(row[field]) > cutoff:
                raise ValueError("Observation captured after snapshot cutoff")
        end = start + timedelta(minutes=30)
        state = "closed" if end <= cutoff else "future" if start > cutoff else "in progress"
        published = timestamp(row["price_published_utc"]) if row["price_published_utc"] else None
        result.append(dict(dataset="Warehouse", delivery_day=day, start_utc=start, snapshot_utc=cutoff,
                           period_state=state, actual_mw=actual, forecast_mw=forecast, gap_mw=gap,
                           eur_mwh=price, price_status=row["price_status"], forecast_basis=basis,
                           price_published_utc=published,
                           price_lag_minutes=(published - end).total_seconds()/60 if published else None))

    # Use the same SQL as the Spark publisher. One snapshot resets both windows at midnight.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE snapshot(start_utc,actual_mw,forecast_mw,gap_mw,
                                            eur_mwh,price_status,forecast_basis)""")
        db.executemany("""INSERT INTO snapshot VALUES(:start_utc,:actual_mw,:forecast_mw,
                      :gap_mw,:eur_mwh,:price_status,:forecast_basis)""", rows)
        enriched = db.execute((ROOT / "enrich.sql").read_text()).fetchall()
    for row, computed in zip(result, enriched, strict=True):
        row.update(zip(WINDOWS, computed[-2:]))
    return result


def schema():
    import pyarrow as pa
    stamp = pa.timestamp("us", tz="UTC")
    return pa.schema([
        ("dataset", pa.string()), ("delivery_day", pa.date32()), ("start_utc", stamp),
        ("snapshot_utc", stamp), ("period_state", pa.string()), ("actual_mw", pa.float64()),
        ("forecast_mw", pa.float64()), ("gap_mw", pa.float64()), ("eur_mwh", pa.float64()),
        ("price_status", pa.string()), ("forecast_basis", pa.string()), ("price_published_utc", stamp),
        ("ramp_mw", pa.float64()), ("trailing_price", pa.float64()), ("price_lag_minutes", pa.float64())
    ])


def select_days(batches, existing):
    """A cutoff identifies one whole daily snapshot. Never mix revisions in one day."""
    previous = {}
    for row in existing:
        previous.setdefault(row["delivery_day"], []).append(row)
    result, seen = [], set()
    for batch in batches:
        day, cutoff = batch[0]["delivery_day"], batch[0]["snapshot_utc"]
        if day in seen:
            raise ValueError(f"Duplicate input day {day}")
        seen.add(day)
        stored = sorted(previous.get(day, []), key=lambda r: r["start_utc"])
        if stored:
            if ([r["start_utc"] for r in stored] != [r["start_utc"] for r in batch]
                    or len({r["snapshot_utc"] for r in stored}) != 1):
                raise ValueError(f"Inconsistent stored day {day}")
            if cutoff < stored[0]["snapshot_utc"]:
                continue
            if cutoff == stored[0]["snapshot_utc"]:
                if stored != batch:
                    raise ValueError(f"Conflicting snapshot for {day} at the same cutoff")
                continue
        result.extend(batch)
    return result


def load(path, snapshots):
    import pyarrow as pa
    from deltalake import DeltaTable, write_deltalake
    batches = [validated_rows(s) for s in snapshots]
    if not batches:
        raise ValueError("No input snapshots")
    path = Path(path).resolve()
    table = DeltaTable(str(path)) if DeltaTable.is_deltatable(str(path)) else None
    existing = []
    if table is not None:
        days = [b[0]["delivery_day"] for b in batches]
        existing = table.to_pyarrow_table(filters=[("delivery_day", "in", days)]).to_pylist()
    incoming = select_days(batches, existing)
    if not incoming:
        return {"version": table.version(), "operation": "skipped", "inserted": 0, "updated": 0}
    source = pa.Table.from_pylist(incoming, schema=schema())
    if table is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_deltalake(str(path), source, mode="error")
        return {"version": DeltaTable(str(path)).version(), "operation": "created",
                "inserted": len(incoming), "updated": 0}
    if {f.name for f in table.schema().fields} != set(schema().names):
        raise ValueError("Unexpected Delta schema. Migrate approved fields before loading.")
    stats = (table.merge(source, KEY, source_alias="s", target_alias="t")
             .when_matched_update_all(predicate="s.snapshot_utc > t.snapshot_utc")
             .when_not_matched_insert_all().execute())
    return {"version": DeltaTable(str(path)).version(), "operation": "merged",
            "inserted": stats["num_target_rows_inserted"], "updated": stats["num_target_rows_updated"]}


def summary(rows):
    closed = [r for r in rows if r["period_state"] == "closed"]
    matched = [r for r in closed if r["eur_mwh"] is not None and r["gap_mw"] is not None]
    return {"rows": len(rows), "closed": len(closed), "matched": len(matched),
            "missing_prices": sum(r["eur_mwh"] is None for r in closed),
            "wind_gaps": sum(r["gap_mw"] is None for r in closed),
            "pre_delivery_matches": sum(r["forecast_basis"] == "pre-delivery" for r in matched)}


def read_js(file, assignment):
    data = file.read_text(encoding="utf-8").strip()
    if not data.startswith(assignment):
        raise ValueError(f"Invalid export: {file}")
    return json.loads(data.removeprefix(assignment).removesuffix(";"))


def snapshots(folder=None):
    if folder is None:
        return read_js(ROOT / "history.js", "window.gridHistory = ")
    return [read_js(folder / "data.js", "window.gridData = "),
            *read_js(folder / "history.js", "window.gridHistory = ")]


def read_version(path, version=None):
    from deltalake import DeltaTable
    table = DeltaTable(str(path), version=version)
    rows = sorted(table.to_pyarrow_table().to_pylist(), key=lambda r: r["start_utc"])
    return table.version(), rows


def migrate_price_lag(path):
    """Allow only the additive v1 -> v2 lag column. Existing records keep nulls."""
    from deltalake import DeltaTable
    from deltalake.schema import Field, PrimitiveType
    table = DeltaTable(str(path))
    names = {f.name for f in table.schema().fields}
    expected = set(schema().names)
    if names == expected:
        return table.version()
    if names != expected - {"price_lag_minutes"}:
        raise ValueError("Unrecognised v1 schema")
    table.alter.add_columns(Field("price_lag_minutes", PrimitiveType("double"), nullable=True))
    return DeltaTable(str(path)).version()


def recovery_demo():
    """Exercise a real Delta restore on disposable data only."""
    from copy import deepcopy
    from deltalake import DeltaTable, write_deltalake
    import pyarrow as pa
    original = snapshots()
    late = deepcopy(original[-1])
    late["asOf"] = "2026-12-23T22:22:00+00:00"
    late["rows"][42].update(eur_mwh=125.0, price_status="received",
                            price_published_utc="2026-12-23T22:21:00+00:00",
                            price_seen_utc="2026-12-23T22:21:30+00:00")
    with tempfile.TemporaryDirectory(prefix="grid-recovery-") as folder:
        path = Path(folder) / "demo"
        initial = pa.Table.from_pylist(validated_rows(original[-1]), schema=schema())
        write_deltalake(str(path), initial.drop(["price_lag_minutes"]))
        evolved = migrate_price_lag(path)
        added = load(path, original[:2])
        version, before = read_version(path)
        corrected = load(path, [late])
        _, after = read_version(path)
        skipped = load(path, [original[-1]])
        _, historical = read_version(path, version)
        DeltaTable(str(path)).restore(version)
        restored_version, restored = read_version(path)
        if (added["inserted"] != 96 or corrected["updated"] != 48 or skipped["operation"] != "skipped"
                or historical != before or restored != before or summary(before)["matched"] != 138
                or summary(after)["matched"] != 139 or restored_version <= corrected["version"]):
            raise RuntimeError("Delta recovery did not reconcile")
        return {"isolated_simulation": True, "schema_version": evolved, "before_version": version,
                "corrected_version": corrected["version"], "restored_version": restored_version,
                "matches": [summary(data)["matched"] for data in (before, after, restored)],
                "older_replay": skipped["operation"], "time_travel_matches_original": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "load", "sync", "history", "read", "demo"])
    parser.add_argument("--version", type=int, help="Read one historical version")
    args = parser.parse_args()
    if args.version is not None and (args.command != "read" or args.version < 0):
        parser.error("Use read --version N with N >= 0")
    if args.command == "check":
        result = summary([r for s in snapshots() for r in validated_rows(s)])
    elif args.command == "demo":
        result = recovery_demo()
    elif args.command == "history":
        from deltalake import DeltaTable
        result = [{k: entry[k] for k in ("version", "operation", "timestamp")}
                  for entry in DeltaTable(str(TABLE)).history()]
    elif args.command == "read":
        version, rows = read_version(TABLE, args.version)
        result = {"version": version, **summary(rows)}
    else:
        folder = ROOT / "warehouse/docker-review" if args.command == "sync" else None
        result = load(TABLE, snapshots(folder))
        version, rows = read_version(TABLE)
        result["current"] = {"version": version, **summary(rows)}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
