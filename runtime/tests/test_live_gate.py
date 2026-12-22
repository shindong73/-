import sys
import unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import live_gate

class LiveGateTests(unittest.TestCase):
    def test_actual_start_uses_authenticated_worker_metadata(self):
        with patch.object(live_gate, "broadcast_details", return_value={
            "live": True, "broadcast_id": "stream-1",
            "started_at": "2026-12-22T10:00:18.523Z"
        }):
            self.assertEqual(live_gate.broadcast_session(), (
                "stream-1", datetime(2026,12,22,10,0,18,tzinfo=timezone.utc)))
            self.assertTrue(live_gate.is_live())

    def test_offline_or_missing_metadata_never_opens_session(self):
        for result in (None, {"live":False}, {"live":True},
                       {"live":True,"broadcast_id":"stream","started_at":"invalid"},
                       {"live":True,"broadcast_id":"stream","started_at":"2026-12-22T10:00:18"}):
            with self.subTest(result=result), patch.object(live_gate,"broadcast_details",return_value=result):
                self.assertIsNone(live_gate.broadcast_session())
                self.assertFalse(live_gate.is_live())

if __name__ == "__main__":
    unittest.main()
