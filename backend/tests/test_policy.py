import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.chain import Snapshot
from app.main import app, current_snapshot
from app.policy import authorize, closed_workflow, invariants

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
EXPIRY = "2026-12-28T20:39:16Z"


def mandate(**overrides):
    base = {
        "id": 1,
        "parent": None,
        "issuer": "owner",
        "holder": "owner",
        "scope": 3,
        "budget": 100_000_000,
        "spent": 0,
        "allocated": 60_000_000,
        "available": 40_000_000,
        "expires": EXPIRY,
        "delegable": True,
        "revoked": False,
        "closed": False,
    }
    base.update(overrides)
    return base


CLOSED = Snapshot(
    balance=0,
    mandates=[
        mandate(spent=100_000_000, allocated=0, available=0, revoked=True, closed=True),
        mandate(
            id=2,
            parent=1,
            scope=1,
            budget=60_000_000,
            spent=25_000_000,
            allocated=0,
            available=35_000_000,
            delegable=False,
            revoked=True,
            closed=True,
        ),
    ],
)


class PolicyTests(unittest.TestCase):
    def test_closed_deployment_passes(self):
        checks = [*invariants(CLOSED), *closed_workflow(CLOSED)]
        self.assertTrue(all(check["ok"] for check in checks), checks)

    def test_balance_mismatch_fails(self):
        drifted = Snapshot(balance=1_000_000, mandates=CLOSED.mandates)
        names = {check["name"]: check["ok"] for check in invariants(drifted)}
        self.assertFalse(names["contract balance matches the open spend"])

    def test_overspend_fails_conservation(self):
        broken = Snapshot(
            balance=0,
            mandates=[mandate(spent=50_000_000, allocated=60_000_000, available=-10_000_000)],
        )
        self.assertFalse(invariants(broken)[0]["ok"])

    def test_closed_mandate_rejects_another_payment(self):
        allowed, reason = authorize(CLOSED.mandates[1], 1, 1_000_000, NOW)
        self.assertFalse(allowed)
        self.assertEqual(reason, "mandate is closed")

    def test_open_child_can_spend_inside_scope_and_budget(self):
        child = mandate(
            id=2,
            parent=1,
            scope=1,
            budget=60_000_000,
            spent=25_000_000,
            allocated=0,
            available=35_000_000,
            delegable=False,
        )
        allowed, reason = authorize(child, 1, 10_000_000, NOW)
        self.assertTrue(allowed, reason)

    def test_analyze_is_outside_a_read_mandate(self):
        child = mandate(id=2, parent=1, scope=1, budget=60_000_000, spent=0, allocated=0, available=60_000_000)
        allowed, reason = authorize(child, 2, 1_000_000, NOW)
        self.assertFalse(allowed)
        self.assertEqual(reason, "operation is outside the mandate scope")

    def test_authorize_endpoint_uses_the_snapshot(self):
        app.dependency_overrides[current_snapshot] = lambda: CLOSED
        try:
            client = TestClient(app)
            verified = client.get("/verify")
            denied = client.post("/authorize", json={"mandate_id": 2, "operation": 1, "cost": 1000000})
        finally:
            app.dependency_overrides.clear()
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(verified.json()["ok"])
        self.assertEqual(
            denied.json(),
            {"allowed": False, "reason": "mandate is closed", "final": False, "cached": False},
        )


if __name__ == "__main__":
    unittest.main()
