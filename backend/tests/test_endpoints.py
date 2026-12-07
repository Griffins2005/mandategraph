import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.blockchain.events import Authority
from app.chain import Snapshot
from app.deployment import OWNER, V2_DEPLOYMENT
from app.parameters import encode_concordium_account

OTHER = encode_concordium_account(bytes([0x41]) + b"\x11" * 31)
STRANGER = encode_concordium_account(bytes([0x32]) + b"\x22" * 31)
from app.dispatch import dispatch
from app.main import app, current_authority, current_settlement_text, current_snapshot

FUTURE = "2027-01-01T00:00:00Z"
CLIENT = TestClient(app)


def node(**overrides):
    base = {
        "id": 1,
        "parent": None,
        "issuer": OWNER,
        "holder": OWNER,
        "scope": 3,
        "budget": 100_000_000,
        "spent": 0,
        "allocated": 0,
        "available": 100_000_000,
        "expires": FUTURE,
        "delegable": True,
        "revoked": False,
        "closed": False,
    }
    base.update(overrides)
    return base


OPEN = Snapshot(balance=100_000_000, mandates=[node()])
CLOSED = Snapshot(
    balance=0,
    mandates=[
        node(spent=100_000_000, allocated=0, available=0, revoked=True, closed=True),
        node(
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
SETTLEMENT = (
    'status "success"\n'
    f"transferred 25.000000 CCD from contract '<13175, 0>' to account '{OWNER}'\n"
    "parameter: "
    + str(
        {
            "cost": 25000000,
            "evidence": [34] + [0] * 31,
            "id": 2,
            "operation": 1,
            "receipt": [17] + [0] * 31,
        }
    ).replace("'", '"')
)


class EndpointTests(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[current_snapshot] = lambda: OPEN
        app.dependency_overrides[current_settlement_text] = lambda: SETTLEMENT
        app.dependency_overrides[current_authority] = lambda: Authority(
            frozenset({OWNER}),
            frozenset({(17,) + (0,) * 31}),
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_dispatch_register_does_not_touch_the_chain(self):
        status, body = dispatch("POST", "/register", {"sender": OWNER, "agent": "new-agent"})
        self.assertEqual(status, 200)
        self.assertEqual(body["reason"], "invalid account")

    def test_catalog_lists_every_route(self):
        body = CLIENT.get("/").json()
        self.assertEqual(len(body["endpoints"]), 19)
        self.assertEqual(CLIENT.get("/health").json(), {"ok": True})
        contract = CLIENT.get("/contract").json()
        self.assertEqual(contract["index"], 13269)
        self.assertEqual(contract["protocol_version"], "v2")
        self.assertNotIn("13175", contract["explorer"])
        transactions = CLIENT.get("/transactions").json()["transactions"]
        self.assertEqual(len(transactions), 14)
        self.assertTrue(all(item["hash"] != "a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4" for item in transactions))
        self.assertEqual(transactions[6]["detail"], "BudgetExceeded · code -18 · 7.815114 CCD")
        evidence = CLIENT.get("/evidence").json()
        self.assertTrue(evidence["ok"])
        self.assertEqual(evidence["source"], "recorded-v2")
        self.assertFalse(evidence["live_query"])
        self.assertTrue(evidence["tx"].startswith("5c5a9f61"))
        self.assertTrue(CLIENT.get("/attacks").json()["ok"])

    def test_mandate_reads(self):
        listed = CLIENT.get("/mandates").json()
        self.assertEqual(listed["balance"], 100_000_000)
        self.assertEqual(CLIENT.get("/mandates/1").json()["scope"], 3)
        self.assertEqual(CLIENT.get("/mandates/9").status_code, 404)

    def test_register_root_delegate_and_settle_previews(self):
        self.assertEqual(
            CLIENT.post("/register", json={"sender": OWNER, "agent": "new-agent"}).json()["reason"],
            "invalid account",
        )
        self.assertEqual(
            CLIENT.post("/register", json={"sender": OWNER, "agent": OTHER}).json()["reason"],
            "authorized",
        )
        self.assertEqual(
            CLIENT.post("/register", json={"sender": OWNER, "agent": OWNER}).json()["reason"],
            "already registered",
        )
        self.assertEqual(
            CLIENT.post("/register", json={"sender": STRANGER, "agent": OTHER}).json()["reason"],
            "owner required",
        )
        root = {"sender": OWNER, "holder": OWNER, "scope": 3, "budget": 100_000_000, "expires": FUTURE}
        self.assertTrue(CLIENT.post("/roots", json=root).json()["allowed"])
        self.assertEqual(
            CLIENT.post("/roots", json={**root, "budget": 0}).json()["reason"],
            "amount must be positive",
        )
        delegation = {
            "sender": OWNER,
            "parent": 1,
            "holder": OWNER,
            "scope": 1,
            "budget": 10_000_000,
            "expires": FUTURE,
        }
        self.assertTrue(CLIENT.post("/delegations", json=delegation).json()["allowed"])
        self.assertEqual(
            CLIENT.post("/delegations", json={**delegation, "budget": 150_000_000}).json()["reason"],
            "budget exceeded",
        )
        fresh = [9] + [0] * 31
        evaluator = V2_DEPLOYMENT.roles["evaluator"]
        self.assertEqual(
            CLIENT.post(
                "/settlements",
                json={"sender": OWNER, "mandate_id": 1, "operation": 1, "cost": 1000, "receipt": fresh},
            ).json()["reason"],
            "evaluator required",
        )
        self.assertTrue(
            CLIENT.post(
                "/settlements",
                json={"sender": evaluator, "mandate_id": 1, "operation": 1, "cost": 1000, "receipt": fresh},
            ).json()["allowed"]
        )
        replay = [17] + [0] * 31
        self.assertEqual(
            CLIENT.post(
                "/settlements",
                json={"sender": evaluator, "mandate_id": 1, "operation": 1, "cost": 1000, "receipt": replay},
            ).json()["reason"],
            "duplicate receipt",
        )
        self.assertEqual(
            CLIENT.post(
                "/settlements",
                json={"sender": evaluator, "mandate_id": 1, "operation": 1, "cost": 1000, "receipt": [256] + [0] * 31},
            ).json()["reason"],
            "invalid receipt",
        )
        self.assertEqual(
            CLIENT.post("/roots", json={**root, "expires": "2027-01-01T00:00:00"}).json()["reason"],
            "invalid expiration",
        )

    def test_revoke_and_close_follow_the_open_tree(self):
        self.assertTrue(CLIENT.post("/revocations", json={"sender": OWNER, "mandate_id": 1}).json()["allowed"])
        self.assertEqual(
            CLIENT.post("/closures", json={"sender": OWNER, "mandate_id": 1}).json()["reason"],
            "not closable",
        )

    def test_closed_tree_rejects_another_change(self):
        app.dependency_overrides[current_snapshot] = lambda: CLOSED
        self.assertTrue(CLIENT.get("/verify").json()["ok"])
        self.assertEqual(
            CLIENT.post("/authorize", json={"mandate_id": 2, "operation": 1, "cost": 1000}).json()["reason"],
            "mandate is closed",
        )
        self.assertEqual(
            CLIENT.post("/delegations", json={"sender": OWNER, "parent": 1, "holder": OWNER, "scope": 1, "budget": 1, "expires": FUTURE}).json()["reason"],
            "inactive",
        )
        self.assertEqual(
            CLIENT.post("/revocations", json={"sender": OWNER, "mandate_id": 1}).json()["reason"],
            "already revoked",
        )
        self.assertEqual(
            CLIENT.post("/closures", json={"sender": OWNER, "mandate_id": 2}).json()["reason"],
            "already revoked",
        )

    def test_authorize_rejects_an_open_child_of_a_revoked_root(self):
        revoked = node(revoked=True, allocated=60_000_000, available=40_000_000)
        child = node(
            id=2,
            parent=1,
            scope=1,
            budget=60_000_000,
            spent=0,
            allocated=0,
            available=60_000_000,
            delegable=False,
        )
        app.dependency_overrides[current_snapshot] = lambda: Snapshot(balance=100_000_000, mandates=[revoked, child])
        body = CLIENT.post("/authorize", json={"mandate_id": 2, "operation": 1, "cost": 1000}).json()
        self.assertFalse(body["allowed"])
        self.assertEqual(body["reason"], "inactive")
        self.assertFalse(body["final"])

    def test_a_preview_is_not_final_authorization(self):
        registered = CLIENT.post("/register", json={"sender": OWNER, "agent": "new-agent"}).json()
        self.assertFalse(registered["final"])
        self.assertFalse(registered["cached"])
        self.assertNotIn("block", registered)
        app.dependency_overrides[current_snapshot] = lambda: Snapshot(
            balance=0,
            mandates=CLOSED.mandates,
            block="ab" * 32,
            cached=True,
        )
        closed = CLIENT.post("/closures", json={"sender": OWNER, "mandate_id": 2}).json()
        self.assertFalse(closed["final"])
        self.assertTrue(closed["cached"])
        self.assertEqual(closed["block"], "ab" * 32)
        self.assertEqual(closed["reason"], "already revoked")


if __name__ == "__main__":
    unittest.main()
