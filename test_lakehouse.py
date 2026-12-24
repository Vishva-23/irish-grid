from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import lakehouse as lake
import lakehouse_seed as seed

ARROW = find_spec("pyarrow") is not None
DELTA = ARROW and find_spec("deltalake") is not None
TOTALS = dict(rows=144, closed=140, matched=138, missing_prices=2, wind_gaps=0, pre_delivery_matches=36)


class LakeContracts(unittest.TestCase):
    def setUp(self):
        self.days = lake.snapshots()
        self.batches = [lake.validated_rows(s) for s in self.days]
        self.rows = sum(self.batches, [])

    def test_calendar_and_enrichment(self):
        self.assertEqual(lake.summary(self.rows), TOTALS)
        self.assertEqual(self.rows[-1]["period_state"], "future")
        self.assertEqual(self.rows[-4]["period_state"], "in progress")
        self.assertEqual(self.rows[1]["ramp_mw"], 181)
        for day in self.batches:
            self.assertIsNone(day[0]["ramp_mw"])
            self.assertIsNone(day[2]["trailing_price"])
            self.assertAlmostEqual(day[3]["trailing_price"], sum(r["eur_mwh"] for r in day[:4]) / 4)
        self.assertIsNone(self.rows[-6]["trailing_price"])

    def test_reject_bad_snapshots(self):
        invalid = [dict(gap_mw=9000), dict(price_status="unavailable"), dict(eur_mwh=float("inf")),
                   dict(actual_mw=-1), dict(actual_seen_utc="2030-01-01T00:00:00Z"),
                   dict(forecast_basis="pre-delivery"), dict(start_utc=self.days[0]["rows"][1]["start_utc"])]
        for changes in invalid:
            broken = deepcopy(self.days[0])
            broken["rows"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                lake.validated_rows(broken)
        with self.assertRaises(ValueError):
            lake.validated_rows(self.days[0] | {"source": "Sample"})
        with self.assertRaises(ValueError):
            lake.validated_rows(self.days[0] | {"asOf": "2026-12-24T00:00:00"})

    def test_incremental_contract(self):
        self.assertEqual(lake.select_days(self.batches, self.rows), [])
        self.assertEqual(lake.select_days(self.batches, self.rows[:96]), self.rows[96:])
        newest = lake.validated_rows(self.days[-1] | {"asOf": "2026-12-23T23:00:00Z"})
        self.assertEqual(lake.select_days(self.batches, self.rows[:96] + newest), [])
        self.assertEqual(lake.select_days([newest], self.rows), newest)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            lake.select_days(self.batches, [self.rows[0] | {"eur_mwh": -20}] + self.rows[1:])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            lake.select_days(self.batches * 2, [])
        with self.assertRaisesRegex(ValueError, "Inconsistent stored"):
            lake.select_days(self.batches, self.rows[1:])

    @unittest.skipUnless(ARROW, "Install requirements-delta.txt")
    def test_parquet_roundtrip(self):
        self.assertEqual(seed.check_archive(lake.ROOT / "sample/IrishGrid-Delta.zip"), TOTALS)
        with TemporaryDirectory() as folder:
            archive = Path(folder) / "reference.zip"
            seed.package(archive)
            self.assertEqual(seed.check_archive(archive), TOTALS)
            with self.assertRaises(FileExistsError):
                seed.package(archive)


@unittest.skipUnless(DELTA, "Install requirements-delta.txt")
class NativeDeltaTests(unittest.TestCase):
    def test_read_reference_at_all_versions(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "lake"
            archive = lake.ROOT / "sample/IrishGrid-Delta.zip"
            with ZipFile(archive) as z:
                z.extractall(path)
            for version, count in enumerate([48, 96, 144]):
                self.assertEqual(len(lake.read_version(path, version)[1]), count)
            self.assertEqual(lake.summary(lake.read_version(path)[1]), TOTALS)
            self.assertEqual(lake.load(path, lake.snapshots())["operation"], "skipped")

    def test_atomic_reject_and_replay(self):
        days = lake.snapshots()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "warehouse"
            self.assertEqual(lake.load(path, days[:1])["inserted"], 48)
            invalid = deepcopy(days[2])
            invalid["rows"].pop()
            with self.assertRaises(ValueError):
                lake.load(path, [days[1], invalid])
            self.assertEqual(lake.read_version(path)[0], 0)
            self.assertEqual(lake.load(path, days)["inserted"], 96)
            self.assertEqual(lake.load(path, days)["operation"], "skipped")
            version, rows = lake.read_version(path)
            self.assertEqual(version, 1)
            self.assertEqual(lake.summary(rows), TOTALS)
            self.assertEqual(lake.migrate_price_lag(path), 1)

    def test_late_price_schema_evolution_and_restore(self):
        result = lake.recovery_demo()
        self.assertEqual(result["matches"], [138, 139, 138])
        self.assertTrue(result["time_travel_matches_original"])
        self.assertEqual(result["schema_version"], 1)
