"""Enrich one atomic dashboard snapshot in Spark and publish it transactionally."""
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read_snapshot(dataset, day):
    if dataset not in ("Sample", "Warehouse"):
        raise ValueError("Invalid dataset")
    path = ROOT / "warehouse" / dataset / day / "data.js"
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("Expected YYYY-MM-DD")
    return parse_snapshot(dataset, day, path.read_text(encoding="utf-8"))


def parse_snapshot(dataset, day, content):
    start = datetime.combine(date.fromisoformat(day), datetime.min.time(), timezone.utc)
    snapshot = json.loads(content.strip().removeprefix("window.gridData = ").removesuffix(";"))
    expected = [(start + timedelta(minutes=30 * i)).isoformat() for i in range(48)]
    if snapshot["source"] != dataset or [r["start_utc"] for r in snapshot["rows"]] != expected:
        raise ValueError("Wrong dataset or incomplete UTC calendar")
    return snapshot


def enrich(rows):
    from pyspark.sql import SparkSession

    spark = (SparkSession.builder.master("local[2]").appName("irish-grid")
             .config("spark.ui.enabled", "false").getOrCreate())
    try:
        schema = """start_utc string, actual_mw double, forecast_mw double, gap_mw double,
                    eur_mwh double, price_status string, forecast_basis string"""
        spark.createDataFrame(rows, schema).createOrReplaceTempView("snapshot")
        return spark.sql((ROOT / "enrich.sql").read_text()).collect()
    finally:
        spark.stop()


def publish(dataset, day, snapshot, rows):
    import psycopg2
    from psycopg2.extras import execute_values

    connection = psycopg2.connect(host="postgres", dbname="grid", user="grid",
                                  password=os.environ["GRID_PASSWORD"])
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute("""CREATE TABLE IF NOT EXISTS public.intervals (
                dataset text NOT NULL, delivery_day date NOT NULL, snapshot_utc timestamptz NOT NULL,
                start_utc timestamptz NOT NULL, actual_mw numeric, forecast_mw numeric,
                gap_mw numeric, eur_mwh numeric, price_status text NOT NULL,
                forecast_basis text NOT NULL, ramp_mw numeric, trailing_price numeric,
                PRIMARY KEY (dataset, start_utc))""")
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (dataset + day,))
            cursor.execute("""SELECT 1 FROM public.intervals
                              WHERE dataset=%s AND delivery_day=%s AND snapshot_utc >= %s LIMIT 1""",
                           (dataset, day, snapshot["asOf"]))
            if cursor.fetchone():
                print("Equal or newer snapshot already loaded")
                return
            cursor.execute("DELETE FROM public.intervals WHERE dataset=%s AND delivery_day=%s",
                           (dataset, day))
            execute_values(cursor, "INSERT INTO public.intervals VALUES %s",
                           [(dataset, day, snapshot["asOf"], *row) for row in rows])
            print(f"Published {len(rows)} intervals for {dataset} {day}")
    finally:
        connection.close()


if __name__ == "__main__":
    dataset, day = sys.argv[1:]
    snapshot = read_snapshot(dataset, day)
    publish(dataset, day, snapshot, enrich(snapshot["rows"]))
