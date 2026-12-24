import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import finish_grid
import grid
import publish
import review


class ReportTests(unittest.TestCase):
    def setUp(self):
        source = (grid.ROOT / "history.js").read_text(encoding="utf-8")
        self.snapshots = json.loads(source.split(" = ", 1)[1].strip().removesuffix(";"))

    def test_closed_and_pre_delivery_counts(self):
        self.assertEqual([review.summary(s) for s in self.snapshots],
                         [(48, 48, 0, 0, 0), (48, 48, 23, 0, 0), (44, 42, 13, 2, 0)])

    def test_export_isolation_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            older, latest = self.snapshots[:2]
            review.build(folder, [latest, older])
            self.assertEqual(publish.parse_snapshot("Warehouse", "2026-12-22",
                             (folder / "data.js").read_text(encoding="utf-8")), latest)
            history = (folder / "history.js").read_text(encoding="utf-8")
            self.assertEqual(json.loads(history.split(" = ")[1].strip()[:-1]), [older])
            review.build(folder, [older])
            self.assertNotIn("2026-12-22", (folder / "history.js").read_text(encoding="utf-8"))

    def test_reject_cross_day_or_incomplete_captures(self):
        first = self.snapshots[0]
        with self.assertRaises(ValueError):
            publish.parse_snapshot("Warehouse", "2026-12-22", json.dumps(first))
        first["rows"].pop()
        with self.assertRaises(ValueError):
            publish.parse_snapshot("Warehouse", "2026-12-21", json.dumps(first))


class ReadinessTests(unittest.TestCase):
    def test_finish_only_retries_flagged_day_and_builds_docker_review(self):
        source = (grid.ROOT / "history.js").read_text(encoding="utf-8")
        history = json.loads(source.split(" = ", 1)[1].strip().removesuffix(";"))
        end = date(2026, 12, 22)
        calls = []

        def fake_compose(*args, **kwargs):
            calls.append(args)
            if "cat" in args:
                day = args[-1].split("/")[-2]
                if day == "2026-12-20":
                    raise RuntimeError("No capture")
                return "window.gridData = " + json.dumps(history[int(day[-2:]) - 21]) + ";"
            return ""

        with patch.object(finish_grid, "command", return_value="Docker"), \
                patch.object(finish_grid, "compose", side_effect=fake_compose), \
                patch.object(finish_grid, "running", return_value=finish_grid.SERVICES), \
                patch.object(finish_grid, "models", return_value=finish_grid.MODELS), \
                patch.object(finish_grid, "daily_status", side_effect=[[end], []]), \
                patch.object(finish_grid, "scheduler", return_value=[]), \
                patch.object(finish_grid, "verify_star", return_value=[]), \
                patch.object(finish_grid, "datetime") as clock, \
                patch.object(review, "build") as build, \
                patch.dict("os.environ", {"GRID_PASSWORD": "test"}), \
                contextlib.redirect_stdout(io.StringIO()):
            clock.now.return_value.date.return_value = end
            issues = finish_grid.check(True)
        self.assertEqual([cmd[-1] for cmd in calls if "sync" in cmd], [end.isoformat()])
        self.assertEqual(len(issues), 1)
        self.assertIn("2026-12-20 snapshot unavailable", issues[0])
        build.assert_called_once_with(Path("warehouse/docker-review"), list(reversed(history[:2])))

    def test_refresh_policy(self):
        day = date(2026, 12, 23)
        row = dict(periods=48, unique_periods=48, age_min=4, closed=20, matched=18, older_gaps=0)
        self.assertEqual(finish_grid.reason(row, day, day), "")
        for update in (dict(periods=47), dict(unique_periods=47), dict(age_min=40),
                       dict(older_gaps=1), dict(matched=0)):
            self.assertTrue(finish_grid.reason(row | update, day, day))
        self.assertTrue(finish_grid.reason(row, date(2026, 12, 22), day))
        self.assertTrue(finish_grid.reason(None, day, day))

    def test_status_mode_never_upgrades_or_refreshes(self):
        with patch.object(finish_grid, "command", return_value="Docker") as run, \
                patch.object(finish_grid, "compose") as compose, \
                patch.object(finish_grid, "running", return_value=finish_grid.SERVICES), \
                patch.object(finish_grid, "models", return_value=finish_grid.MODELS), \
                patch.object(finish_grid, "daily_status", return_value=[date(2026, 12, 22)]), \
                patch.object(finish_grid, "scheduler", return_value=[]), \
                patch.object(finish_grid, "verify_star", return_value=[]), \
                patch.dict("os.environ", {"GRID_PASSWORD": "test"}), \
                contextlib.redirect_stdout(io.StringIO()):
            issues = finish_grid.check(False)
        self.assertIn("2026-12-22", issues[0])
        run.assert_called_once_with("docker", "info", "--format", "{{.ServerVersion}}")
        compose.assert_called_once_with("config", "--quiet")
