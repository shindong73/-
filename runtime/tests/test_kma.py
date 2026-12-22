import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector
import kma

ORIGIN = datetime(2026, 12, 22, 23, 58, 24, tzinfo=kma.KST)
START = ORIGIN - timedelta(minutes=10)
PLACE = "충남 서천군 동쪽 9km 지역"


def bulletin(value="4.2", place=PLACE):
    return f"""<table><tr><th>지진속보</th></tr>
    <tr><th>발생시각</th><td>2026년 12월 22일 23시 58분 24초</td></tr>
    <tr><th>추정규모</th><td><strong>{value}</strong></td></tr>
    <tr><th>추정위치</th><td>{place} ( 위도:36.09 N, 경도:126.79 E )</td></tr>
    <tr><th>예상진도</th><td>최대진도 Ⅴ</td></tr></table>"""


def catalog(value="3.6"):
    return f"""<table><tr><td>72</td><td>2026/12/22 23:58:24</td>
    <td>{value}</td><td>12</td><td>Ⅴ</td><td>36.09 N</td><td>126.79 E</td>
    <td>{PLACE}</td><td>지도</td></tr></table>"""


class KmaTests(unittest.TestCase):
    def test_threshold(self):
        for value, allowed in [("3.9",False), ("4.0",True), ("5.6",True)]:
            for report in (kma.parse_bulletin(bulletin(value)), kma.parse_catalog(catalog(value))):
                _, new = kma.reconcile(report, [], ORIGIN, START)
                self.assertEqual(bool(new),allowed)
        self.assertEqual(kma.parse_bulletin(bulletin(place="일본 오키나와 해역")), [])
        with self.assertRaises(ValueError):
            kma.parse_bulletin(bulletin("3.99"))
        self.assertEqual(kma.parse_bulletin(bulletin())[0].stamp, "2026-12-22T14:58:24Z")

    def test_stale_offline_or_already_analyzed(self):
        early = kma.parse_bulletin(bulletin())
        late = kma.parse_catalog(catalog())
        for when, start, reports in [(ORIGIN, START, early+late),
                                    (ORIGIN+timedelta(minutes=16), START, early),
                                    (ORIGIN+timedelta(seconds=2), ORIGIN+timedelta(seconds=1), early)]:
            self.assertEqual(kma.reconcile(reports, [], when, start), ([], []))
        with patch.dict(os.environ, NEWS_AI_ENABLED="1"), patch("collector.broadcast_session", return_value=None), patch("kma.fetch") as fetch:
            collector.run("live")
            fetch.assert_not_called()

    def test_revisions(self):
        initial = kma.parse_bulletin(bulletin())
        pending, new = kma.reconcile(initial, [], ORIGIN, START)
        self.assertIn("추정 규모 4.2", new[0]["title"])
        self.assertFalse(kma.reconcile(initial, pending, ORIGIN, START)[1])
        for value in ("3.6","4.0","4.2","4.5"):
            final = kma.parse_catalog(catalog(value))
            later = ORIGIN + timedelta(minutes=4)
            updated, changes = kma.reconcile(initial + final, pending, later, START)
            self.assertEqual(len(updated), 1)
            self.assertEqual(bool(changes), value!="4.2")
            if changes:
                self.assertIn("4.2 → "+value, changes[0]["title"])
            self.assertFalse(kma.reconcile(initial, updated, later, START)[1])

    def test_fast_path_and_history(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, NEWS_AI_ENABLED="1"), \
             patch("collector.STORE_PATH", Path(temp)/"seen.json"), \
             patch("collector.OUT_PATH", Path(temp)/"out.json"), \
             patch("collector.broadcast_session", return_value=("stream",START)), \
             patch("collector.now_utc", return_value=ORIGIN) as now, \
             patch("kma.fetch", return_value=(kma.parse_bulletin(bulletin()),[])) as fetch, \
             patch("collector.fetch_rss") as rss, patch("ai_news.review_candidates") as review:
            first = collector.run("live")
            now.return_value = ORIGIN + timedelta(minutes=4)
            fetch.return_value = (kma.parse_catalog(catalog()), [])
            second = collector.run("live")
            self.assertEqual(len(first["items"]), 1)
            self.assertEqual(len(second["items"]), 1)
            self.assertEqual(second["items"][0]["event"],first["items"][0]["event"])
            self.assertIn("[정정]",second["items"][0]["title"])
            self.assertEqual(len(second["delivery_log"]), 2)
            self.assertNotEqual(first["last_live_scan_at"], second["last_live_scan_at"])
            rss.assert_not_called()
            review.assert_not_called()

    def test_filtered_rss_and_partial_failure(self):
        self.assertTrue(kma.news_item(dict(title="서천 규모 3.6 지진 발생", kind="disaster")))
        self.assertFalse(kma.news_item(dict(title="국회 추경 규모 3.6조원 확정")))
        def read(url):
            if url == kma.CATALOG:
                raise TimeoutError()
            return bulletin()
        entries, errors = kma.fetch(read)
        self.assertEqual(len(errors),1)
        self.assertEqual(entries[0].magnitude,42)
