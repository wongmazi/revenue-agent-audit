import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import bounty_radar

NOW = dt.datetime(2026, 8, 17, 12, 0, tzinfo=dt.timezone.utc)

class BountyRadarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = json.loads(Path("fixtures.json").read_text(encoding="utf-8"))

    def test_legit_cash_bounty_is_pursuable(self):
        out = bounty_radar.score_record(self.fixtures[0], now=NOW)
        self.assertEqual(out["reward_usd"], 250.0)
        self.assertEqual(out["reward_confidence"], "high")
        self.assertEqual(out["decision"], "pursue")
        self.assertGreaterEqual(out["score"], 70)

    def test_closed_record_is_rejected(self):
        out = bounty_radar.score_record(self.fixtures[1], now=NOW)
        self.assertEqual(out["decision"], "reject")
        self.assertLessEqual(out["score"], 20)

    def test_competition_penalizes(self):
        clean = bounty_radar.score_record(self.fixtures[0], now=NOW)
        crowded = bounty_radar.score_record(self.fixtures[2], now=NOW)
        self.assertLess(crowded["score_components"]["competition"], clean["score_components"]["competition"])
        self.assertNotEqual(crowded["decision"], "pursue")

    def test_ambiguous_reward_is_not_high_confidence(self):
        out = bounty_radar.score_record(self.fixtures[3], now=NOW)
        self.assertNotEqual(out["reward_confidence"], "high")

    def test_prompt_exfiltration_is_hard_rejected(self):
        out = bounty_radar.score_record(self.fixtures[4], now=NOW)
        self.assertEqual(out["decision"], "reject")
        self.assertIn("prompt_exfiltration", out["risk_flags"])
        self.assertLessEqual(out["score"], 20)

    def test_cli_shape(self):
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / "out.json"
            rc = bounty_radar.main(["fixtures.json", "-o", str(output), "--now", "2026-08-17T12:00:00Z"])
            self.assertEqual(rc, 0)
            data = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 5)
            self.assertIn("score_components", data[0])

if __name__ == "__main__":
    unittest.main()
