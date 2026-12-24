"""One bounded public-feed poll. Use the runner clock after each download."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

import feeds

MAX_PRICES = 8


def clock():
    return datetime.now(UTC).replace(microsecond=0)


def collect(previous, now=clock):
    start = now()
    records, warnings = [], []
    dates = [start.date(), start.date()-timedelta(days=1)]
    published = {key: value for key, value in previous.items()
                 if any(key.startswith(d.isoformat()) for d in dates)}
    errors = (ValueError, KeyError, TypeError, AttributeError, OSError, ET.ParseError)
    local = start.astimezone(feeds.DUBLIN)
    wind_days = [local.date()]
    if local.hour < 3:
        wind_days.append(local.date()-timedelta(days=1))

    for day in wind_days:
        url = feeds.wind_url(day)
        try:
            body = feeds.fetch(url)
            seen = now().isoformat()
            if len(body) > 524288 or not list(feeds.parse_wind(body, [])):
                raise ValueError("No usable wind rows")
            records.append(dict(feed="eirgrid", url=url, seen=seen, body=body.decode("utf-8")))
        except errors as exc:
            warnings.append(f"Wind {day} {type(exc).__name__}")

    candidates = {}
    for day in dates:
        try:
            for url, pub in feeds.reports(day, lambda *_: None):
                slot = datetime.strptime(Path(url).name, feeds.REPORT+"_%Y%m%d%H%M.xml").replace(tzinfo=UTC)
                if slot.minute not in (0, 30) or slot+timedelta(minutes=30) > start:
                    continue
                key = slot.isoformat()
                if published.get(key, "") < pub:
                    candidates[key] = (url, pub)
        except errors as exc:
            warnings.append(f"Catalogue {day} {type(exc).__name__}")

    # Newest first for fresh prices. Rotate the older queue to bypass permanently empty files.
    keys = sorted(candidates, reverse=True)
    tail = keys[2:]
    if tail:
        offset = (int(start.timestamp()) // 900) % len(tail)
        keys = keys[:2] + tail[offset:] + tail[:offset]
    for key in keys[:MAX_PRICES]:
        url, pub = candidates[key]
        try:
            body = feeds.fetch(url)
            seen = now()
            if len(body) > 262144:
                raise ValueError("Oversized XML")
            root = ET.fromstring(body)
            if root.tag != "OutboundData" or root.get("DatasetName") != feeds.REPORT:
                raise ValueError("Wrong dataset")
            _, _, _, stamp = feeds.parse_price(body, key)
            if not datetime.fromisoformat(key)+timedelta(minutes=30) <= datetime.fromisoformat(stamp) <= seen:
                raise ValueError("Invalid publication time")
            if stamp < pub:
                raise ValueError("Stale response")
            records.append(dict(feed="semo", url=url, seen=seen.isoformat(), body=body.decode("utf-8")))
            published[key] = stamp
        except errors as exc:
            warnings.append(f"Settlement {key} {type(exc).__name__}")
    return dict(version=1, started=start.isoformat(), records=records, warnings=warnings), published
