import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.chain import recorded_v2_snapshot
from app.identity.registry import (
    RECORDED_SAMPLE,
    agents_by_owner,
    counterparty_allowed,
    delegation_gate,
    lookup,
    public_sample,
    verify_roles,
)
from app.policy import closed_workflow, invariants


class RegistryBoundaryTests(unittest.TestCase):
    def test_allowlist_is_not_a_registry_proof(self):
        hit = lookup("worker", frozenset({"worker"}))
        decision = counterparty_allowed(hit, {"cis8004_registered": False}, require_registry=True)
        self.assertFalse(decision["allowed"])
        self.assertIn("CIS-8004", decision["reason"])

    def test_owner_lookup_uses_the_supplied_registry_response(self):
        def transport(account: str) -> dict:
            return {"network": "testnet", "agents": [], "account": account}

        report = verify_roles({"worker": "32YbTAHTmUrm2KcVF9NkweZNHufH6NipYGQMwS49BKHWy8XXgs"}, transport=transport)
        self.assertTrue(report["ok"])
        self.assertFalse(report["enforced_by_mandate_contract"])
        self.assertEqual(report["registry"]["index"], 12802)
        self.assertFalse(report["roles"][0]["cis8004_registered"])
        self.assertFalse(report["roles"][0]["live_query"])

    def test_registry_requirement_refuses_an_unregistered_holder(self):
        self.assertIsNone(delegation_gate("worker", {"worker"}))
        previous = os.environ.get("MANDATEGRAPH_REQUIRE_REGISTRY")
        os.environ["MANDATEGRAPH_REQUIRE_REGISTRY"] = "1"
        try:
            refused = delegation_gate(
                "32YbTAHTmUrm2KcVF9NkweZNHufH6NipYGQMwS49BKHWy8XXgs",
                {"32YbTAHTmUrm2KcVF9NkweZNHufH6NipYGQMwS49BKHWy8XXgs"},
                transport=lambda account: {"agents": [], "account": account},
            )
        finally:
            if previous is None:
                os.environ.pop("MANDATEGRAPH_REQUIRE_REGISTRY", None)
            else:
                os.environ["MANDATEGRAPH_REQUIRE_REGISTRY"] = previous
        self.assertEqual(refused[0], False)
        self.assertIn("CIS-8004", refused[1])

    def test_a_wallet_mismatch_is_not_a_bound_agent(self):
        report = agents_by_owner(
            "acct",
            transport=lambda account: {
                "agents": [{"owner_account": account, "agent_wallet": "other-wallet", "status": "Active"}]
            },
        )
        self.assertFalse(report["cis8004_registered"])
        self.assertIn("wallet", report["reason"])

    def test_public_sample_is_not_a_mandate_role(self):
        sample = public_sample(transport=lambda token_id: dict(RECORDED_SAMPLE, token_id_u64=token_id))
        from app.deployment import V2_DEPLOYMENT

        self.assertEqual(sample["token_id"], "1852")
        self.assertTrue(sample["owner_matches_wallet"])
        self.assertFalse(sample["mandategraph_role"])
        self.assertNotIn(sample["owner_account"], V2_DEPLOYMENT.roles.values())
        self.assertFalse(sample["live_query"])

    def test_recorded_v2_tree_conserves_the_closed_balance(self):
        snapshot = recorded_v2_snapshot("offline")
        self.assertTrue(all(check["ok"] for check in invariants(snapshot)))
        self.assertTrue(all(check["ok"] for check in closed_workflow(snapshot)))
