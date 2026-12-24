import json
import unittest
from datetime import date
from unittest.mock import patch

import feeds
import grid

DAY = date.fromisoformat(feeds.SAMPLE_DAY)
AFTER = "2026-12-21T13:00:00Z"
LATER = "2026-12-22T13:00:00Z"


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.db = grid.connect(":memory:")
        self.addCleanup(self.db.close)
        self.files = list(feeds.sample_files())
        for file in self.files:
            grid.ingest(self.db, *file, AFTER)

    def report(self, cutoff=LATER):
        return grid.gold(self.db, DAY, cutoff)

    def test_sample(self):
        rows = self.report()
        self.assertEqual(len(rows), 48)
        self.assertEqual([i for i, r in enumerate(rows) if r["eur_mwh"] is None], [16, 17, 18, 20])
        self.assertEqual(rows[17]["price_status"], "empty report")
        self.assertEqual(rows[16]["price_status"], "unavailable")
        self.assertEqual(rows[6]["eur_mwh"], -9.49)
        self.assertEqual(rows[10]["gap_mw"], 1199)
        self.assertEqual(rows[25]["eur_mwh"], 479.15)
        self.assertEqual(rows[25]["gap_mw"], -131.5)
        self.assertTrue(all(r["forecast_basis"] == "retrospective" for r in rows))

    def test_idempotent(self):
        before = self.report()
        for file in self.files:
            grid.ingest(self.db, *file, LATER)
        self.assertEqual(self.report(), before)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM bronze").fetchone()[0], 47)

    def test_late_price_and_as_of(self):
        before = self.report()
        feed, path, body = self.files[1]
        late = body.replace(b"T00:", b"T08:").replace(b"T01:", b"T09:")
        grid.ingest(self.db, feed, path.replace("0000.xml", "0800.xml"), late, LATER)
        after = self.report()
        self.assertEqual(after[16]["eur_mwh"], 34.21)
        self.assertEqual([i for i in range(48) if before[i] != after[i]], [16])
        self.assertEqual(before, self.report(AFTER))

    def test_correction_and_older_publication(self):
        feed, path, body = self.files[1]
        correction = body.replace(b"34.21", b"49.00").replace(b"T01:00", b"T02:00")
        grid.ingest(self.db, feed, path, correction, LATER)
        grid.ingest(self.db, feed, path, body, "2026-12-23")
        self.assertEqual(self.report("2026-12-24")[0]["eur_mwh"], 49)
        self.assertEqual(self.report(AFTER)[0]["eur_mwh"], 34.21)

    def test_pre_delivery_priority(self):
        data = json.loads(self.files[0][2])
        for r in data["Rows"][:2]:
            r["MW_ACTUAL"] = None
            r["MW_FORECAST"] = "5000"
        data["Rows"] = data["Rows"][:2]
        grid.ingest(self.db, "eirgrid", "early", json.dumps(data).encode(), "2026-12-19T23:59:59Z")
        row = self.report()[0]
        self.assertEqual(row["forecast_mw"], 5000)
        self.assertEqual(row["actual_mw"], 4113)
        self.assertEqual(row["forecast_basis"], "pre-delivery")

    def test_partial_wind_and_bad_measurement(self):
        data = json.loads(self.files[0][2])
        data["Rows"] = data["Rows"][:2]
        data["Rows"][1]["MW_ACTUAL"] = "NaN"
        grid.ingest(self.db, "eirgrid", "incomplete", json.dumps(data).encode(), "2026-12-20T01:00Z")
        row = self.report("2026-12-20T02:00Z")[0]
        self.assertIsNone(row["gap_mw"])
        self.assertIsNone(row["actual_mw"])
        self.assertEqual(row["forecast_mw"], 4576.5)

    def test_dublin_clock(self):
        self.assertEqual(feeds.wind_time("01-07-2026 01:00:00"), "2026-07-01T00:00:00+00:00")
        for day in ("25-10-2026", "29-03-2026"):
            with self.assertRaises(ValueError):
                feeds.wind_time(day + " 01:15:00")

    def test_http_sync_and_skip_cached_prices(self):
        def respond(url):
            if "static-reports" in url:
                return json.dumps({"items": [{"ResourceName": self.files[1][1].split("/")[-1],
                                   "PublishTime": "2026-12-20T01:00:04"}],
                                   "pagination": {"totalPages": 1}}).encode()
            return self.files[0 if "WIND" in url else 1][2]
        with patch("feeds.fetch", side_effect=respond) as fetch:
            self.assertEqual(grid.sync(self.db, DAY, False), [])
            self.assertEqual(fetch.call_count, 3)
            self.assertEqual(grid.sync(self.db, DAY, False), [])
            self.assertEqual(fetch.call_count, 5)

    def test_failed_network(self):
        with patch("feeds.fetch", side_effect=OSError("unavailable")):
            self.assertEqual(len(grid.sync(self.db, DAY, False)), 2)
        self.assertEqual(len(self.report()), 48)
