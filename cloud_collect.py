"""One bounded public-feed poll. Use the runner clock after each download."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import time
from urllib.error import HTTPError
from xml.etree import ElementTree as ET

import feeds

MAX_PRICES = 64
MAX_RECORDS = MAX_PRICES + 2
POLL_BUDGET = 300  # Leave time for one in-flight request, sealing and a git push.


def clock():
    return datetime.now(UTC).replace(microsecond=0)


def collect(previous, now=clock, last_poll=None):
    start = now()
    deadline = time.monotonic() + POLL_BUDGET
    records, warnings = [], []
    dates = [start.date(), start.date()-timedelta(days=1)]
    published = {key: value for key, value in previous.items()
                 if any(key.startswith(d.isoformat()) for d in dates)}
    errors = (ValueError, KeyError, TypeError, AttributeError, OSError, ET.ParseError)
    local = start.astimezone(feeds.DUBLIN)
    wind_days = [local.date()]
    prior = datetime.fromisoformat(last_poll) if last_poll else None
    gap = int((start-prior).total_seconds()) if prior else None
    if gap is not None and gap > 1800:
        warnings.append(f"Delayed poll. Previous poll was {gap//60} minutes ago")
    # A runner may start after the entire midnight refresh window has passed.
    if local.hour < 3 or (prior and (prior.astimezone(feeds.DUBLIN).date() < local.date()
                                   or gap > 1800)):
        wind_days.append(local.date()-timedelta(days=1))

    for day in wind_days:
        if time.monotonic() >= deadline:
            warnings.append("Wind refresh deferred due to time limit")
            break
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
        if time.monotonic() >= deadline:
            warnings.append("Catalogue refresh deferred due to time limit")
            break
        try:
            for url, pub in feeds.reports(day, lambda *_: None):
                slot = datetime.strptime(Path(url).name, feeds.REPORT+"_%Y%m%d%H%M.xml").replace(tzinfo=UTC)
                if (slot.minute not in (0, 30) or slot+timedelta(minutes=30) > start
                        or datetime.fromisoformat(pub) > start):
                    continue
                key = slot.isoformat()
                if published.get(key, "") < pub:
                    candidates[key] = (url, pub)
        except errors as exc:
            warnings.append(f"Catalogue {day} {type(exc).__name__}")

    # Prioritise the newest two slots, then reports leaving the two-day window.
    keys = sorted(candidates)
    queue = keys[-2:][::-1] + keys[:-2]
    for i, key in enumerate(queue[:MAX_PRICES]):
        if time.monotonic() >= deadline:
            warnings.append("Price refresh deferred due to time limit")
            break
        if i:
            time.sleep(0.5)
        url, pub = candidates[key]
        try:
            body = feeds.fetch(url)
            seen = now()
            if len(body) > 49152:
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
        except HTTPError as exc:
            warnings.append(f"Settlement {key} HTTP {exc.code}")
            if exc.code in (401, 403, 429):
                break
        except errors as exc:
            warnings.append(f"Settlement {key} {type(exc).__name__}")
    pending = sum(published.get(k, "") < pub for k, (_, pub) in candidates.items())
    if pending:
        warnings.append(f"{pending} listed settlement reports still outstanding")
    return dict(version=1, started=start.isoformat(), records=records, warnings=warnings,
                gap_seconds=gap, outstanding=pending), published
