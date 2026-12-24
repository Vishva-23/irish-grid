import base64
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import grid_events as events
import lakehouse as lake


class StreamingTests(unittest.TestCase):
    def setUp(self):
        self.items = list(events.replay())
        self.db = events.ledger(":memory:")
        self.addCleanup(self.db.close)
        self.writes = []
        self.rejects = {}

    def process(self, offset, item):
        return events.handle(self.db, str(offset), *item, self.writes.append, self.rejects.__setitem__)

    def test_replay_reconciles_every_interval(self):
        for i, item in enumerate(self.items):
            self.process(i, item)
        self.process(6, self.items[0])
        self.assertEqual(self.writes, lake.snapshots())
        rows = [r for s in self.writes for r in lake.validated_rows(s)]
        self.assertEqual(lake.summary(rows), dict(rows=144, closed=140, matched=138,
                                                missing_prices=2, wind_gaps=0, pre_delivery_matches=36))
        self.assertEqual(events.totals(self.db), dict(applied=3, duplicate=2, stale=1, invalid=1))
        self.assertEqual(set(self.rejects), {"5"})
        self.assertEqual(base64.b64decode(json.loads(self.rejects["5"])["payload_b64"]), self.items[5][1])

    def test_correction_and_conflicting_cutoff(self):
        key, payload = self.items[0]
        self.process(0, (key, payload))
        day = json.loads(payload)
        day["rows"][0]["eur_mwh"] += 1
        self.assertEqual(self.process(1, (key, events.encode(day))), "conflict")
        day["asOf"] = "2026-12-22T22:16:00+00:00"
        self.assertEqual(self.process(2, (key, events.encode(day))), "applied")
        self.assertEqual(self.process(3, (key, payload)), "stale")
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(json.loads(self.rejects["1"])["outcome"], "conflict")

    def test_invalid_key_sample_slot_and_tombstone(self):
        key, payload = self.items[0]
        day = json.loads(payload)
        for i, item in enumerate([(b"2026-12-22", payload), (key, None), (key, b"\xff"),
                                  (key, events.encode(dict(day, source="Sample"))),
                                  (key, events.encode(dict(day, rows=day["rows"][1:]))),
                                  (key, b'{"rows":null}')]):
            self.assertEqual(self.process(i, item), "invalid")
        self.assertEqual(len(self.rejects), 6)
        self.assertEqual(self.writes, [])

    def test_sink_errors_do_not_advance_receipts(self):
        fail = Mock(side_effect=OSError("disk unavailable"))
        for i in [0, 5]:
            with self.assertRaises(OSError):
                events.handle(self.db, str(i), *self.items[i], fail, fail)
        self.assertEqual(events.totals(self.db), {})
        self.assertEqual(self.process(0, self.items[0]), "applied")
        self.assertEqual(self.process(5, self.items[5]), "invalid")

    def test_persistent_restart(self):
        with tempfile.TemporaryDirectory() as work:
            for expected in ["applied", "replayed_offset"]:
                with closing(events.ledger(Path(work) / "audit.db")) as db:
                    outcome = events.handle(db, "topic:0:1", *self.items[0], self.writes.append, None)
                    self.assertEqual(outcome, expected)
                    self.assertEqual(events.totals(db), {"applied": 1})
        self.assertEqual(len(self.writes), 1)

    def test_only_publish_changed_captures_after_acknowledgement(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            key, payload = self.items[0]
            day = key.decode()
            (folder / day).mkdir()
            path = folder / day / "data.js"
            path.write_bytes(b"window.gridData = " + payload + b";\n")
            sent = {}
            pending = list(events.capture_events(folder, sent))
            self.assertEqual(list(events.capture_events(folder, sent)), pending)
            self.assertEqual(pending[0][2], payload)
            sent[day] = pending[0][1]
            self.assertEqual(list(events.capture_events(folder, sent)), [])
            path.write_bytes(b"window.gridData = {};\n")
            self.assertEqual(len(list(events.capture_events(folder, sent))), 1)
