"""Offline checks for the scheduled collector and private replay."""
import json
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from cryptography.exceptions import InvalidTag

import cloud_collect as collector
import cloud_replay
import feeds
import grid_cloud as cloud


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime(2026, 1, 3, 10, 7, tzinfo=UTC)
        self.day = self.now.date()
        self.slot = self.now.replace(hour=8, minute=0)
        self.name = feeds.report_name(self.slot)
        self.pub = self.slot + timedelta(hours=1)
        self.wind = json.dumps({"Status":"Success", "Rows":[
            dict(Effective_Date=f"03-01-2026 08:{m}:00", Region="ALL", MW_ACTUAL=120, MW_FORECAST=130)
            for m in ("00","15")]}).encode()

    def get(self, url):
        if url.startswith(feeds.WIND):
            return self.wind
        if "/static-reports?" in url:
            items = [dict(ResourceName=self.name, PublishTime=self.pub.isoformat())] if "20260103" in url else []
            return json.dumps({"items":items, "pagination":{"totalPages":1}}).encode()
        if url != feeds.MARKET+"/documents/"+self.name:
            raise AssertionError("Wrong document URL")
        return (f'<OutboundData DatasetName="{feeds.REPORT}" PublishTime="{self.pub.isoformat()}">'
                f'<{feeds.REPORT} StartTime="{self.slot.isoformat()}" '
                f'EndTime="{(self.slot+timedelta(minutes=30)).isoformat()}" '
                'ImbalanceSettlementPrice="0"/></OutboundData>').encode()

    def test_roundtrip(self):
        with patch.object(feeds, "fetch", side_effect=self.get):
            doc, state = collector.collect({}, lambda:self.now)
            second, _ = collector.collect(state, lambda:self.now)
        self.assertEqual(len(doc["records"]), 2)
        self.assertEqual([r["feed"] for r in second["records"]], ["eirgrid"])
        path = self.root/"key.pem"
        pub = cloud.keys(path)
        key = cloud.ser.load_pem_private_key(path.read_bytes(), password=None)
        blob = cloud.seal(doc, pub, "poll.bin")
        self.assertNotIn(b"MW_FORECAST", blob)
        self.assertEqual(cloud.unseal(blob, key, "poll.bin"), doc)
        with self.assertRaises(InvalidTag):
            cloud.unseal(blob, key, "wrong.bin")
        with self.assertRaises(InvalidTag):
            cloud.unseal(blob[:-1]+bytes([blob[-1]^1]), key, "poll.bin")
        original = dict(doc["records"][0], seen=self.slot.replace(hour=7).isoformat())
        records = [original, *doc["records"]]
        for _ in range(2):
            stats = cloud_replay.replay(records, self.root)["days"][str(self.day)]
            self.assertEqual((stats["matched"], stats["pre_delivery_matches"]), (1, 1))
        newer = cloud_replay.replay(doc["records"], self.root/"separate")
        self.assertEqual(newer["days"][str(self.day)]["pre_delivery_matches"], 0)

    def test_bad_price_and_failed_wind_are_isolated(self):
        for bad in ("documents", "smartgriddashboard"):
            def get(url):
                return b"not xml or json" if bad in url else self.get(url)
            with patch.object(feeds, "fetch", side_effect=get):
                doc, state = collector.collect({}, lambda:self.now)
            self.assertEqual(len(doc["records"]), 1)
            self.assertTrue(doc["warnings"])
            self.assertEqual(bool(state), bad != "documents")

    def test_utc_midnight_and_late_report(self):
        now = self.now.replace(hour=0, minute=7)
        with patch.object(feeds, "fetch", side_effect=self.get):
            doc, state = collector.collect({}, lambda:now)
        self.assertFalse(state)
        self.assertEqual(len(doc["records"]),2)
        self.assertEqual(doc["records"][1]["url"],feeds.wind_url(now.date()-timedelta(days=1)))

    def test_delayed_poll_recovers_more_than_eight_and_keeps_real_timestamps(self):
        def offers(day, save):
            for i in range(48):
                dt = datetime.combine(day, datetime.min.time(), UTC) + timedelta(minutes=30*i)
                yield feeds.MARKET+"/documents/"+feeds.report_name(dt), (dt+timedelta(hours=1)).isoformat()

        def fetch(url):
            if url.startswith(feeds.WIND):
                return self.wind
            self.slot = datetime.strptime(Path(url).name, feeds.REPORT+"_%Y%m%d%H%M.xml").replace(tzinfo=UTC)
            self.name = feeds.report_name(self.slot)
            self.pub = self.slot+timedelta(hours=1)
            return self.get(url)

        start = self.now.replace(hour=22)
        with patch.object(feeds, "fetch", side_effect=fetch), patch.object(feeds, "reports", offers), \
                patch.object(collector.time, "sleep"):
            doc, state = collector.collect({}, lambda:start, self.now.isoformat())
            self.assertEqual(doc["gap_seconds"], 12*3600)
            self.assertEqual(len(state), 64)
            self.assertEqual(len(doc["records"]), 66)
            self.assertTrue(all(i["seen"] == start.isoformat() for i in doc["records"]))
            self.assertTrue(all(i["feed"] == "eirgrid" for i in doc["records"][:2]))
            self.assertEqual(sum(k.startswith("2026-01-02") for k in state), 48)
            self.assertEqual(doc["outstanding"], 27)
            path = self.root / "key"
            blob = cloud.seal(doc, cloud.keys(path), "full")
            private = cloud.ser.load_pem_private_key(path.read_bytes(), password=None)
            self.assertEqual(cloud.unseal(blob, private, "full"), doc)
            later, updated = collector.collect(state, lambda:start, start.isoformat())
            self.assertEqual(later["outstanding"], 0)
            self.assertEqual(len(updated), 91)

    def test_timeout_preserves_wind(self):
        with patch.object(feeds,"fetch",side_effect=self.get), \
                patch.object(collector.time,"monotonic",side_effect=[0, 0, 302]):
            doc, state = collector.collect({},lambda:self.now)
        self.assertEqual(len(doc["records"]), 1)
        self.assertEqual(doc["records"][0]["feed"], "eirgrid")
        self.assertEqual(state, {})
        self.assertIn("time limit", doc["warnings"][0])

    def test_isolated_append_only_tree(self):
        repo = self.root / "fixture"
        subprocess.run(["git","init","-q",str(repo)],check=True)
        pub = cloud.keys(self.root/"key")
        cmd = cloud.git
        def local(*args, **kwargs):
            if args[0] == "push":
                self.assertEqual(args[1],"origin")
                sha, branch = args[2].split(":")
                self.assertEqual(branch, "refs/heads/captures")
                return cmd("update-ref",branch,sha)
            return cmd(*args, **kwargs)
        with patch.object(cloud,"ROOT",repo), patch.object(cloud,"git",side_effect=local):
            with patch.object(feeds,"fetch",side_effect=self.get):
                doc, state = collector.collect({}, lambda:self.now)
            cloud.publish(None, doc, state, "100-1", pub)
            first = cmd("rev-parse",cloud.BRANCH)
            cloud.publish(first, doc, state, "101-1", pub)
            self.assertEqual(cmd("rev-parse",cloud.BRANCH+"^"), first)
            paths = cmd("ls-tree","-r","--name-only", cloud.BRANCH).splitlines()
            self.assertEqual(paths,["polls/2026-01-03/100-1.bin","polls/2026-01-03/101-1.bin","status.json"])
            self.assertNotIn("MW_ACTUAL",cmd("show",cloud.BRANCH+":status.json"))
