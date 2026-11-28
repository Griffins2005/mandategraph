import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.allocate import reserve
from app.main import app

ROOT = 100_000_000
SCOPE = 3


def child(name, ccd, scope):
    return {"name": name, "budget": ccd * 1_000_000, "scope": scope}


STARTER = [child("data", 25, 1), child("analysis", 35, 2), child("validation", 15, 1)]


class AllocateTests(unittest.TestCase):
    def test_starter_sandbox_reserves_75_and_leaves_25(self):
        result = reserve(ROOT, SCOPE, STARTER)
        self.assertTrue(result["ok"])
        self.assertEqual(result["reserved"], 75_000_000)
        self.assertEqual(result["available"], 25_000_000)
        self.assertEqual([item["name"] for item in result["accepted"]], ["data", "analysis", "validation"])

    def test_extra_50_is_rejected_without_releasing_earlier_reservations(self):
        result = reserve(ROOT, SCOPE, [*STARTER, child("extra", 50, 1)])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reserved"], 75_000_000)
        self.assertEqual(result["available"], 25_000_000)
        self.assertEqual(result["rejected"]["name"], "extra")
        self.assertEqual(result["rejected"]["reason"], "budget exceeded")

    def test_scope_outside_the_parent_is_rejected(self):
        result = reserve(ROOT, SCOPE, [child("data", 25, 4)])
        self.assertEqual(result["rejected"]["reason"], "scope escalation")
        self.assertEqual(result["accepted"], [])

    def test_allocate_endpoint(self):
        response = TestClient(app).post(
            "/allocate",
            json={"root_budget": ROOT, "parent_scope": SCOPE, "requests": STARTER},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["available"], 25_000_000)


if __name__ == "__main__":
    unittest.main()
