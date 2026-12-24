"""Offline release checks for the Power BI project in this repository."""
import base64
import importlib.util
import json
import re
import unittest
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
POWER = ROOT / "power-bi"
spec = importlib.util.spec_from_file_location("build_report", POWER / "build_report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


class PowerBITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ZipFile(POWER / "IrishGrid.zip") as archive:
            cls.files = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        cls.docs = {name: json.loads(raw) for name, raw in cls.files.items()
                    if not name.endswith((".md", ".pq"))}
        cls.table = cls.docs[report.MODEL + "model.bim"]["model"]["tables"][0]

    def test_release_contents(self):
        self.assertEqual(self.docs, dict(report.project()))
        self.assertEqual(set(self.files) - set(self.docs), {"README.md", "PostgreSQL.pq"})
        for name in ("README.md", "PostgreSQL.pq"):
            self.assertEqual(self.files[name], (POWER / name).read_text(encoding="utf-8"))
        self.assertIn('href="power-bi/IrishGrid.zip"',
                      (ROOT / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn("GRID_PASSWORD", str(self.files))

    def test_embedded_data(self):
        code = "\n".join(self.table["partitions"][0]["source"]["expression"])
        payload = re.search(r'Binary.FromText\("([^"]+)"', code).group(1)
        rows = json.loads(base64.b64decode(payload, validate=True))
        self.assertEqual(len(rows), 144)
        self.assertEqual(len(set(row[1] for row in rows)), 144)
        self.assertEqual(set(row[0] for row in rows), {"2026-12-21", "2026-12-22", "2026-12-23"})
        closed = [r for r in rows if r[6] == "closed"]
        paired = [r for r in closed if r[4] is not None and r[5] is not None]
        self.assertEqual((len(closed), len(paired)), (140, 138))
        self.assertEqual(sum(r[8] == "pre-delivery" for r in paired), 36)
        self.assertEqual([r[1] for r in closed if r[5] is None],
                         ["2026-12-23 21:00", "2026-12-23 21:30"])
        self.assertTrue(all(r[4] is not None for r in closed))
        self.assertEqual(Counter(r[6] for r in rows), {"closed": 140, "future": 3, "in progress": 1})

    def test_time_series_have_continuous_axes(self):
        types = {c["name"]: c["dataType"] for c in self.table["columns"]}
        self.assertEqual(types["Start UTC"], "dateTime")
        series = [d["visual"] for d in self.docs.values()
                  if d.get("visual", {}).get("visualType") in ("lineChart", "clusteredColumnChart")]
        self.assertEqual(len(series), 2)
        for visual in series:
            axis = visual["objects"]["categoryAxis"][0]["properties"]
            self.assertEqual(axis["axisType"], report.literal("Scalar"))
            time = visual["query"]["queryState"]["Category"]["projections"][0]
            self.assertEqual(time["queryRef"], "Intervals.Start UTC")

    def test_visual_bindings_and_layout(self):
        fields = {kind: {k["name"] for k in self.table[group]}
                  for kind, group in (("Measure", "measures"), ("Column", "columns"))}
        for page in report.PAGES:
            visuals = [d for name, d in self.docs.items()
                       if page in name and name.endswith("/visual.json")]
            self.assertEqual(len(visuals), 9)
            boxes = []
            for v in visuals:
                pos = v["position"]
                x, y = pos["x"], pos["y"]
                right, bottom = x + pos["width"], y + pos["height"]
                self.assertTrue(0 <= x < right <= 1280 and 0 <= y < bottom <= 720)
                for a, b, c, d in boxes:
                    self.assertTrue(x >= c or y >= d or right <= a or bottom <= b)
                boxes.append((x, y, right, bottom))
                for role in v["visual"].get("query", {}).get("queryState", {}).values():
                    for p in role["projections"]:
                        kind, field = next(iter(p["field"].items()))
                        self.assertEqual(field["Expression"]["SourceRef"]["Entity"], self.table["name"])
                        self.assertIn(field["Property"], fields[kind])
