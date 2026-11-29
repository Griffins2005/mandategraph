import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.attacks import run_attacks
from app.main import app
from app.policy import settle

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
EXPIRY = "2026-12-28T20:39:16Z"
RECEIPT = (17,) + (0,) * 31


def mandate():
    return {
        "id": 2,
        "parent": None,
        "scope": 1,
        "budget": 60_000_000,
        "spent": 0,
        "allocated": 0,
        "available": 60_000_000,
        "expires": EXPIRY,
        "revoked": False,
        "closed": False,
    }


class AttackTests(unittest.TestCase):
    def test_every_attack_is_blocked(self):
        report = run_attacks()
        self.assertTrue(report["ok"], report)
        self.assertEqual(len(report["attacks"]), 6)
        self.assertEqual([attack["kind"] for attack in report["attacks"]], ["policy"] * 5 + ["testnet"])

    def test_overspend_follows_the_reject_code(self):
        missed = run_attacks('status "rejected"\n\'delegate\' in \'mandate\' failed with code -14\n')
        self.assertFalse(missed["attacks"][-1]["blocked"])
        self.assertEqual(missed["attacks"][-1]["kind"], "testnet")

    def test_a_fresh_payment_is_still_allowed(self):
        node = mandate()
        allowed, reason = settle("evaluator", "evaluator", node, [node], 1, 1_000_000, RECEIPT, set(), NOW)
        self.assertTrue(allowed, reason)

    def test_attacks_endpoint(self):
        response = TestClient(app).get("/attacks")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])


if __name__ == "__main__":
    unittest.main()
