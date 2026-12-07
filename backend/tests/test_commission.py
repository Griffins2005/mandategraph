import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.commission import run_commission
from app.agents.planner import plan_objective
from app.deployment import V2_SETTLEMENT
from app.evidence.continuity import verify_execution_record


ROOT = Path(__file__).resolve().parents[2]
WORKER = "32YbTAHTmUrm2KcVF9NkweZNHufH6NipYGQMwS49BKHWy8XXgs"


class CommissionTests(unittest.TestCase):
    def test_the_plan_depends_on_the_objective(self):
        inspection = plan_objective(
            {
                "repository": "contracts/mandate/src",
                "commit": "HEAD",
                "budget": 4_000_000,
                "operations": ["inspect"],
            }
        )
        subcontract = plan_objective(
            {
                "repository": "contracts/mandate/src",
                "commit": "HEAD",
                "budget": 4_000_000,
                "operations": ["inspect", "subcontract"],
            }
        )
        refused = plan_objective(
            {
                "repository": "contracts/mandate/src",
                "commit": "HEAD",
                "budget": 4_000_000,
                "operations": ["trade"],
            }
        )
        self.assertTrue(inspection["ok"])
        self.assertEqual(inspection["depth"], 1)
        self.assertEqual(len(inspection["jobs"]), 1)
        self.assertTrue(subcontract["ok"])
        self.assertEqual(subcontract["depth"], 2)
        self.assertLess(subcontract["jobs"][1]["budget"], subcontract["jobs"][0]["budget"])
        self.assertLess(subcontract["jobs"][0]["budget"], subcontract["budget"])
        self.assertFalse(refused["ok"])
        self.assertIn("not permitted", refused["reason"])
        tiny = plan_objective(
            {
                "repository": "contracts/mandate/src",
                "commit": "HEAD",
                "budget": 999,
                "operations": ["inspect"],
            }
        )
        escaped = plan_objective(
            {
                "repository": "../secrets",
                "commit": "HEAD",
                "budget": 4_000_000,
                "operations": ["inspect"],
            }
        )
        self.assertFalse(tiny["ok"])
        self.assertFalse(escaped["ok"])

    def test_the_http_workflow_keeps_research_and_inspection_apart(self):
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        research = client.post("/workflow")
        self.assertEqual(research.status_code, 200)
        self.assertEqual(research.json()["execution"], "reference-ledger")
        self.assertFalse(research.json()["chain_submitted"])
        inspected = client.post(
            "/workflow",
            json={
                "repository": "contracts/mandate/src",
                "commit": "HEAD",
                "budget": 4_000_000,
                "operations": ["inspect"],
                "acceptance": {"max_unsafe": 0},
            },
        )
        self.assertEqual(inspected.status_code, 200)
        body = inspected.json()
        self.assertEqual(body["execution"], "repository-inspection")
        self.assertTrue(body["ok"])
        self.assertFalse(body["chain_submitted"])
        self.assertEqual(body["voucher"]["status"], "blocked")

    def test_repository_inspection_changes_with_the_selection_and_does_not_submit(self):
        broad = run_commission(
            {
                "repository": "contracts/mandate/src",
                "commit": "HEAD",
                "budget": 4_000_000,
                "operations": ["inspect"],
                "acceptance": {"max_unsafe": 0},
            }
        )
        narrow = run_commission(
            {
                "repository": "contracts/mandate/src",
                "commit": "HEAD",
                "budget": 4_000_000,
                "operations": ["inspect", "subcontract"],
                "acceptance": {"max_unsafe": 0, "subcontract_glob": "errors.rs"},
            }
        )
        self.assertTrue(broad["ok"])
        self.assertFalse(broad["chain_submitted"])
        self.assertEqual(broad["voucher"]["status"], "blocked")
        self.assertGreater(broad["artifacts"][0]["file_count"], 1)
        self.assertTrue(narrow["ok"])
        self.assertEqual(narrow["plan"]["depth"], 2)
        self.assertEqual(narrow["artifacts"][1]["file_count"], 1)
        self.assertNotEqual(broad["artifacts"][0]["evidence_hex"], narrow["artifacts"][1]["evidence_hex"])
        self.assertEqual(
            narrow["incorporation"]["subcontractor_evidence"],
            narrow["artifacts"][1]["evidence_hex"],
        )

    def test_historical_settlement_continuity_rejects_another_artifacts_digest(self):
        artifact = json.loads((ROOT / "evidence" / "v2" / "historical-deliverable.json").read_text())
        canonical = json.dumps(artifact, sort_keys=True, separators=(",", ":")).encode()
        import hashlib

        digest = hashlib.sha256(canonical).hexdigest()
        self.assertEqual(digest, V2_SETTLEMENT["evidence"])
        record = {
            "artifact_sha256": digest,
            "voucher_evidence": digest,
            "settlement_evidence": V2_SETTLEMENT["evidence"],
            "execution_wallet": WORKER,
            "mandate_holder": V2_SETTLEMENT["paid_to"],
            "payment_recipient": WORKER,
            "settlement_tx": V2_SETTLEMENT["hash"],
            "mandate_id": V2_SETTLEMENT["mandate_id"],
        }
        self.assertTrue(verify_execution_record(record)["ok"])
        swapped = dict(record, artifact_sha256="ab" * 32)
        rejected = verify_execution_record(swapped)
        self.assertFalse(rejected["ok"])
        self.assertTrue(any("differ" in item for item in rejected["mismatches"]))
