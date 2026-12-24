"""Rebuild Irish Grid exports from timestamped cloud observations without touching local captures."""
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import feeds
import grid
import lakehouse

BASE = Path(__file__).resolve().parent / "warehouse" / "cloud"


def validate(record):
    feed, url, seen, text = (record[k] for k in ("feed", "url", "seen", "body"))
    stamp = lakehouse.timestamp(seen)
    if stamp > datetime.now(UTC) + timedelta(minutes=2):
        raise ValueError("Future capture timestamp")
    body = text.encode("utf-8")
    if len(body) > 524288:
        raise ValueError("Oversized capture")
    if feed == "eirgrid":
        local = stamp.astimezone(feeds.DUBLIN).date()
        if url not in {feeds.wind_url(local + timedelta(days=n)) for n in (-1, 0, 1)}:
            raise ValueError("Unexpected wind resource")
        values = list(feeds.parse_wind(body, []))
        if not values:
            raise ValueError("Empty wind capture")
    elif feed == "semo":
        name = urlsplit(url).path.split("/")[-1]
        start = datetime.strptime(name, feeds.REPORT + "_%Y%m%d%H%M.xml").replace(tzinfo=UTC)
        if url != feeds.MARKET + "/documents/" + feeds.report_name(start):
            raise ValueError("Unexpected price resource")
        values = [feeds.parse_price(body, start.isoformat())]
        if not start + timedelta(minutes=30) <= lakehouse.timestamp(values[0][3]) <= stamp:
            raise ValueError("Invalid publication time")
    else:
        raise ValueError("Unknown feed")
    days = {lakehouse.timestamp(v[1]).date() for v in values}
    if any(not -1 <= (stamp.date()-day).days <= 14 for day in days):
        raise ValueError("Unexpected delivery day")
    return feed, url, body, seen


def replay(records, folder=BASE):
    """The time of the download, never the replay time, determines forecast eligibility."""
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    with closing(grid.connect(folder/"cloud.db")) as db:
        for record in records:
            args = validate(record)
            grid.ingest(db, *args)
        cutoff = db.execute("SELECT max(captured_utc) FROM bronze").fetchone()[0]
        if not cutoff:
            raise ValueError("No observations to replay")
        days = db.execute("SELECT DISTINCT substr(start_utc,1,10) FROM silver ORDER BY 1").fetchall()
        summary = {}
        for (day,) in days:
            date = datetime.fromisoformat(day).date()
            rows = grid.gold(db, date, cutoff)
            snap = dict(source="Warehouse", asOf=cutoff, rows=rows)
            stats = lakehouse.summary(lakehouse.validated_rows(snap))
            grid.export(rows, folder/"Warehouse"/day, "Warehouse", cutoff)
            summary[day] = stats
        info = dict(last_capture_utc=cutoff, days=summary)
        (folder/"summary.json").write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8")
        return info
