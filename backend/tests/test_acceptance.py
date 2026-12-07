"""Judge checklist for the default v2 product. No node and no registry network."""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.blockchain.events import load_authority
from app.chain import graph_payload, load_snapshot, recorded_v2_snapshot
from app import chain
from app.deployment import V2_DEPLOYMENT, V2_SETTLEMENT
from app.main import app, current_snapshot
from app.policy import closed_workflow, invariants
from app.story import execution_story

CLIENT = TestClient(app)
V1_OVERSPEND = "a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4"


class RecordedV2AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = recorded_v2_snapshot("node down")
        app.dependency_overrides[current_snapshot] = lambda: self.snapshot

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_the_recorded_tree_reconciles_and_stays_on_v2(self):
        self.assertTrue(all(check["ok"] for check in invariants(self.snapshot)))
        self.assertTrue(all(check["ok"] for check in closed_workflow(self.snapshot)))
        self.assertEqual(self.snapshot.balance, 0)
        funded = self.snapshot.totals["total_funded"]
        settled = self.snapshot.totals["total_settled"]
        refunded = self.snapshot.totals["total_refunded"]
        self.assertEqual((funded, settled, refunded), (100_000_000, 25_000_000, 75_000_000))
        self.assertEqual(funded, settled + refunded)

        contract = CLIENT.get("/contract").json()
        self.assertEqual(contract["index"], 13269)
        self.assertEqual(contract["protocol_version"], "v2")
        self.assertNotIn("13175", contract["explorer"])
        self.assertEqual(contract["roles"]["worker"], V2_DEPLOYMENT.roles["worker"])
        self.assertNotEqual(contract["roles"]["evaluator"], contract["roles"]["owner"])

        transactions = CLIENT.get("/transactions").json()["transactions"]
        hashes = {item["hash"] for item in transactions}
        self.assertNotIn(V1_OVERSPEND, hashes)
        self.assertEqual(transactions[6]["detail"], "BudgetExceeded · code -18 · 7.815114 CCD")
        self.assertIn("-4", transactions[7]["detail"])
        self.assertIn("-25", transactions[9]["detail"])
        self.assertIn("-28", transactions[11]["detail"])

        evidence = CLIENT.get("/evidence").json()
        self.assertEqual(evidence["source"], "recorded-v2")
        self.assertFalse(evidence["live_query"])
        self.assertEqual(evidence["tx"], V2_SETTLEMENT["hash"])
        self.assertEqual(evidence["settlement"]["cost"], 25_000_000)
        self.assertEqual(evidence["settlement"]["paid_to"], V2_DEPLOYMENT.roles["worker"])
        self.assertTrue(evidence["settlement"]["via_voucher"])

        mandates = CLIENT.get("/mandates").json()
        self.assertEqual(mandates["balance"], 0)
        self.assertTrue(CLIENT.get("/verify").json()["ok"])

        payload = graph_payload(self.snapshot)
        self.assertIn("dcontractAddressIndex=13269", payload["explorer"])
        self.assertIn("node down", payload["note"])
        self.assertEqual(payload["roles"]["orchestrator"], mandates["mandates"][0]["holder"])
        self.assertEqual(payload["roles"]["worker"], mandates["mandates"][1]["holder"])

    def test_preview_authority_comes_from_the_v2_registration(self):
        authority = load_authority()
        self.assertEqual(
            authority.agents,
            frozenset({V2_DEPLOYMENT.roles["orchestrator"], V2_DEPLOYMENT.roles["worker"]}),
        )
        self.assertIn(tuple(bytes.fromhex(V2_SETTLEMENT["receipt"])), authority.receipts)
        self.assertNotIn((17,) + (0,) * 31, authority.receipts)
        owner = V2_DEPLOYMENT.roles["owner"]
        evaluator = V2_DEPLOYMENT.roles["evaluator"]
        fresh = [9] + [0] * 31
        self.assertEqual(
            CLIENT.post(
                "/settlements",
                json={"sender": owner, "mandate_id": 2, "operation": 1, "cost": 1000, "receipt": fresh},
            ).json()["reason"],
            "evaluator required",
        )
        self.assertEqual(
            CLIENT.post(
                "/settlements",
                json={"sender": evaluator, "mandate_id": 2, "operation": 1, "cost": 1000, "receipt": fresh},
            ).json()["reason"],
            "inactive",
        )


class StoryAndRecordedModeTests(unittest.TestCase):
    def test_recorded_mode_is_labeled_and_stays_on_v2(self):
        previous = os.environ.get("MANDATEGRAPH_SNAPSHOT")
        os.environ["MANDATEGRAPH_SNAPSHOT"] = "recorded"
        chain._cached = None
        chain._cached_at = 0.0
        try:
            snapshot = load_snapshot()
        finally:
            if previous is None:
                os.environ.pop("MANDATEGRAPH_SNAPSHOT", None)
            else:
                os.environ["MANDATEGRAPH_SNAPSHOT"] = previous
            chain._cached = None
            chain._cached_at = 0.0
        self.assertEqual(snapshot.contract_index, 13269)
        self.assertEqual(snapshot.source, "recorded-v2")
        self.assertIn("MANDATEGRAPH_SNAPSHOT=recorded", snapshot.note)
        self.assertNotIn("Live read failed", snapshot.note)
        self.assertNotIn("13175", snapshot.note)

    def test_git_audit_is_not_the_on_chain_voucher(self):
        story = execution_story()
        self.assertFalse(story["chain_submitted_by_this_report"])
        self.assertFalse(story["registry_checked_during_settlement"])
        self.assertEqual(story["live_delegation_depth"], 1)
        self.assertTrue(story["reference_task"]["ok"])
        self.assertGreater(story["reference_task"]["file_count"], 0)
        self.assertFalse(story["reference_task"]["matches_on_chain_evidence"])
        self.assertEqual(story["settlement"]["evidence"], V2_SETTLEMENT["evidence"])
        self.assertTrue(story["reconciliation"]["ok"])
        self.assertEqual(story["reconciliation"]["balance_micro_ccd"], 0)
        body = CLIENT.get("/story").json()
        self.assertEqual(body["settlement"]["hash"], V2_SETTLEMENT["hash"])
        self.assertIn("not the evidence hash", body["reference_task"]["note"])
