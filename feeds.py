"""Adapters for EirGrid variable generation and SEMO BM-026."""
import csv
import json
import math
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

DUBLIN = ZoneInfo("Europe/Dublin")
ROOT = Path(__file__).resolve().parent
SAMPLE_DAY = "2026-12-20"
REPORT = "PUB_30MinAvgImbalPrc"
MARKET = "https://reports.sem-o.com"
WIND = "https://www.vargen.smartgriddashboard.com/api/export"


def utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC).isoformat(timespec="seconds")


def number(value):
    if isinstance(value, bool):
        raise ValueError("boolean measurement")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite measurement")
    return result


def wind_time(label):
    wall = datetime.strptime(label, "%d-%m-%Y %H:%M:%S")
    local = wall.replace(tzinfo=DUBLIN)
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError("ambiguous or nonexistent Dublin timestamp")
    if wall.minute % 15 or wall.second:
        raise ValueError("off-grid wind reading")
    return local.astimezone(UTC).isoformat()


def parse_wind(body, problems):
    data = json.loads(body)
    if data.get("Status") != "Success" or not data.get("Rows"):
        raise ValueError("unsuccessful or empty wind export")
    values = {}
    for row in data["Rows"]:
        try:
            if row["Region"] != "ALL":
                raise ValueError("wrong region")
            start = wind_time(row["Effective_Date"])
        except (ValueError, KeyError, TypeError) as error:
            problems.append((None, str(error)))
            continue
        for metric, field in (("actual", "MW_ACTUAL"), ("forecast", "MW_FORECAST")):
            try:
                if row[field] in (None, ""):
                    continue
                value = number(row[field])
                if value < 0:
                    raise ValueError("negative wind MW")
                key = (metric, start)
                if key in values and values[key] != value:
                    values[key] = None
                    raise ValueError("conflicting duplicate")
                values[key] = value
            except (ValueError, KeyError, TypeError) as error:
                problems.append((start, f"{metric} {error}"))
    for (metric, start), value in values.items():
        if value is not None:
            yield metric, start, value, None


def parse_price(body, expected):
    root = ET.fromstring(body)
    rows = root.findall("{*}" + REPORT)
    if not rows:
        raise ValueError("empty report")
    if len(rows) != 1:
        raise ValueError("multiple price rows")
    row = rows[0].attrib
    start = utc(row["StartTime"])
    end = utc(row["EndTime"])
    if start != expected or datetime.fromisoformat(start).minute % 30:
        raise ValueError("unexpected settlement time")
    if datetime.fromisoformat(end) - datetime.fromisoformat(start) != timedelta(minutes=30):
        raise ValueError("incorrect duration")
    return "price", start, number(row["ImbalanceSettlementPrice"]), utc(root.attrib["PublishTime"])


def wind_url(day):
    return f"{WIND}/{day:%Y%m%d}0000/{day:%Y%m%d}2359/ALL/WIND?FORMAT=JSON"


def report_name(start):
    return f"{REPORT}_{start:%Y%m%d%H%M}.xml"


def sample_files():
    # Compact extracts reconstructed into feed-shaped records for offline parsing.
    yield "eirgrid", "sample/wind.json", (ROOT / "sample/wind.json").read_bytes()
    with (ROOT / "sample/settlements.csv").open(encoding="utf-8") as file:
        for record in csv.DictReader(file):
            start = datetime.fromisoformat(record["start_utc"])
            report = ET.Element("OutboundData", PublishTime=record["published_utc"])
            if record["eur_mwh"]:
                ET.SubElement(report, REPORT, StartTime=start.isoformat(),
                              EndTime=(start + timedelta(minutes=30)).isoformat(),
                              ImbalanceSettlementPrice=record["eur_mwh"])
            yield "semo", "sample/" + report_name(start), ET.tostring(report)


def fetch(url):
    for attempt in range(3):
        try:
            request = Request(url, headers={"User-Agent": "IrishGridIntelligence/1.0"})
            with urlopen(request, timeout=25) as response:
                return response.read()
        except (URLError, TimeoutError, ConnectionError) as error:
            if isinstance(error, HTTPError) and error.code < 500 and error.code != 429:
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def reports(day, save):
    prefix = f"{REPORT}_{day:%Y%m%d}"
    base = f"{MARKET}/api/v1/documents/static-reports?ResourceName={prefix}&page_size=100"
    page = 1
    while True:
        url = f"{base}&page={page}"
        body = fetch(url)
        save("catalogue", url, body)
        data = json.loads(body)
        for item in data["items"]:
            name = item["ResourceName"]
            if re.fullmatch(prefix + r"[0-9]{4}\.xml", name):
                yield f"{MARKET}/documents/{name}", utc(item["PublishTime"])
        if page >= data["pagination"]["totalPages"]:
            break
        page += 1
