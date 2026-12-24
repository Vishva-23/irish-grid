"""A Kafka record is one atomic revision of a UTC day, including unpriced slots."""
import base64
import hashlib
import json
import sqlite3
from datetime import timedelta

from lakehouse import timestamp, validated_rows


def encode(snapshot):
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def replay():
    """Three real snapshots plus controlled delivery faults, isolated from production."""
    from lakehouse import snapshots
    first, second, third = snapshots()
    older = dict(first, asOf=(timestamp(first["asOf"]) - timedelta(minutes=5)).isoformat())
    for item in (first, second, third, second, older):
        yield item["rows"][0]["start_utc"][:10].encode(), encode(item)
    yield b"2026-12-23", b'{"rows":['


def decode(key, payload):
    if not payload or len(payload) > 400_000:
        raise ValueError("empty or oversized snapshot")
    snapshot = json.loads(payload)
    rows = validated_rows(snapshot)
    day = rows[0]["delivery_day"].isoformat()
    if key != day.encode():
        raise ValueError("Kafka key must match delivery day")
    for row in rows:
        if not isinstance(row["price_status"], str) or not row["price_status"].strip():
            raise ValueError("invalid price status")
    cutoff = rows[0]["snapshot_utc"].isoformat(timespec="microseconds")
    return day, cutoff, hashlib.sha256(encode(snapshot)).hexdigest(), snapshot


def ledger(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS applied (
            day TEXT PRIMARY KEY, cutoff TEXT NOT NULL, digest TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS receipts (
            event_id TEXT PRIMARY KEY, outcome TEXT NOT NULL
        );
    """)
    return db


def handle(db, event_id, key, payload, write_day, send_reject):
    """Single writer. Never acknowledge a failed sink. Replay after a crash is safe for Delta."""
    if db.execute("SELECT 1 FROM receipts WHERE event_id=?", (event_id,)).fetchone():
        return "replayed_offset"
    try:
        day, cutoff, digest, snapshot = decode(key, payload)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError,
            sqlite3.ProgrammingError) as error:
        outcome, reason = "invalid", type(error).__name__ + ": " + str(error)[:160]
    else:
        previous = db.execute("SELECT cutoff,digest FROM applied WHERE day=?", (day,)).fetchone()
        if previous and cutoff < previous[0]:
            outcome = "stale"
        elif previous and cutoff == previous[0]:
            if digest == previous[1]:
                outcome = "duplicate"
            else:
                outcome, reason = "conflict", "same UTC cutoff, different payload"
        else:
            # lakehouse.load rechecks the cutoff even after a crash before the receipt.
            write_day(snapshot)
            outcome = "applied"

    if outcome in ("invalid", "conflict"):
        send_reject(event_id, encode({
            "event_id": event_id, "outcome": outcome, "reason": reason,
            "key_b64": base64.b64encode(key or b"").decode(),
            "payload_b64": base64.b64encode((payload or b"")[:400_000]).decode(),
            "original_bytes": len(payload or b""),
        }))
    with db:
        if outcome == "applied":
            db.execute("INSERT OR REPLACE INTO applied VALUES (?,?,?)", (day, cutoff, digest))
        db.execute("INSERT INTO receipts VALUES (?,?)", (event_id, outcome))
    return outcome


def totals(db):
    return dict(db.execute("SELECT outcome,count(*) FROM receipts GROUP BY outcome"))


def capture_events(folder, sent):
    """Read only atomic warehouse exports. Caller advances sent after broker acknowledgement."""
    for path in sorted(folder.glob("????-??-??/data.js")):
        day = path.parent.name
        payload = path.read_bytes().strip().removeprefix(b"window.gridData = ").removesuffix(b";")
        digest = hashlib.sha256(payload).hexdigest()
        if sent.get(day) != digest:
            yield day, digest, payload
