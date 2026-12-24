import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import grid
import publish


class PublishTests(unittest.TestCase):
    def test_windows(self):
        day = "2026-12-20"
        with tempfile.TemporaryDirectory() as folder, patch.object(publish, "ROOT", Path(folder)):
            target = Path(folder) / "warehouse" / "Sample" / day
            import csv
            with (grid.ROOT / "intervals.csv").open() as source:
                rows = list(csv.DictReader(source))
            grid.export(rows, target, "Sample", "2026-12-21T13:00:00Z")
            snapshot = publish.read_snapshot("Sample", day)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE snapshot(start_utc, actual_mw REAL, forecast_mw REAL,
                   gap_mw REAL, eur_mwh REAL, price_status, forecast_basis)""")
        db.executemany("""INSERT INTO snapshot VALUES(:start_utc,:actual_mw,:forecast_mw,
                       :gap_mw,NULLIF(:eur_mwh,''),:price_status,:forecast_basis)""", snapshot["rows"])
        result = db.execute((grid.ROOT / "enrich.sql").read_text()).fetchall()
        self.assertEqual(len(result), 48)
        self.assertIsNone(result[0][-2])
        self.assertEqual(result[1][-2], -69)
        self.assertAlmostEqual(result[3][-1], 22.88)
        self.assertIsNone(result[19][-1])
