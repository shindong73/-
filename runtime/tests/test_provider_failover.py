import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
CFG = {"_ai_mode": True, "headline_max_age_minutes": 30,
       "warning_max_age_minutes": 15, "exclude_unfavorable_dem_news": False}

class ProviderFailoverTests(unittest.TestCase):
    def test_direct_first_and_google_groups_rotate(self):
        seen = set()
        for minute in range(4):
            direct, core, specialist = collector.live_request_groups(
                NOW + timedelta(minutes=minute), True)
            self.assertEqual(direct, collector.DIRECT_RSS_FEEDS)
            self.assertEqual(len(core), 8)
            self.assertEqual(len(specialist), 4)
            self.assertTrue(all("news.google.com" not in u for _, u in direct))
            self.assertTrue(all("news.google.com" in u for _, u in core + specialist))
            seen.update(specialist)
        self.assertEqual(seen, set(collector.FOCUSED_FEEDS + collector.ETHICS_FEEDS +
                                   collector.PRESIDENT_FEEDS + collector.DISASTER_FEEDS))

    def test_naver_optional_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(collector.naver_enabled())
        with patch.dict(os.environ, {"NAVER_CLIENT_ID": "test", "NAVER_CLIENT_SECRET": "test"}, clear=True):
            self.assertTrue(collector.naver_enabled())

    def test_naver_accepts_only_fresh_original_publisher(self):
        title = "이재명 대통령, 국무회의에서 정부 정책 발표"
        rows = [
            {"title": title, "originallink": "https://news.kbs.co.kr/news/view.do?ncd=1",
             "pubDate": format_datetime(NOW - timedelta(minutes=1))},
            {"title": title, "originallink": "https://news.kbs.co.kr.evil.example/article",
             "pubDate": format_datetime(NOW - timedelta(minutes=1))},
            {"title": title, "originallink": "https://www.yna.co.kr/view/AKR1",
             "pubDate": format_datetime(NOW - timedelta(minutes=60))},
            {"title": title, "link": "https://n.news.naver.com/article/1/2",
             "pubDate": format_datetime(NOW - timedelta(minutes=1))},
        ]
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({"items": rows}).encode()
        with patch.dict(os.environ, {"NAVER_CLIENT_ID": "test", "NAVER_CLIENT_SECRET": "test"}, clear=True), \
             patch.object(collector, "urlopen", return_value=response):
            items = collector.fetch_naver_news("대통령", NOW, CFG)
        self.assertEqual([x["source"] for x in items], ["KBS"])
        self.assertFalse(items[0]["caption_ready"])

    def test_direct_html_is_not_reported_as_rss_success(self):
        with patch.object(collector, "get_url", return_value=b"<html></html>"):
            with self.assertRaises(ValueError):
                collector.fetch_rss("JTBC", collector.JTBC_DIRECT_POLITICS_RSS, NOW, CFG)

if __name__ == "__main__":
    unittest.main()
