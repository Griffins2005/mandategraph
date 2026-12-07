"""The public evidence files have to match the code a judge can read."""

import hashlib
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.deployment import V2_CONTRACT, V2_DEPLOYMENT, V2_SETTLEMENT

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "evidence" / "v2"


def _load(name: str) -> dict:
    import json

    return json.loads((EVIDENCE / name).read_text())


class ReleaseBundleTests(unittest.TestCase):
    def test_public_files_match_the_recorded_v2_constants(self):
        deployment = _load("deployment.json")
        settlement = _load("settlement.json")
        story = _load("story.json")
        registry = _load("registry.json")
        module = _load("module.json")
        live = _load("live-check.json")

        self.assertEqual(deployment["contract"]["index"], 13269)
        self.assertEqual(deployment["module_ref"], V2_CONTRACT["module"])
        self.assertEqual(deployment["roles"], V2_DEPLOYMENT.roles)
        self.assertNotIn("export", json_text(deployment).lower())

        self.assertEqual(settlement["transaction"], V2_SETTLEMENT["hash"])
        self.assertEqual(settlement["cost_micro_ccd"], 25_000_000)
        self.assertEqual(settlement["fee_micro_ccd"], 23_540_263)
        self.assertEqual(settlement["paid_to"], V2_DEPLOYMENT.roles["worker"])
        self.assertEqual(settlement["evidence"], V2_SETTLEMENT["evidence"])
        self.assertIn("finalized transaction", settlement["signature"])
        self.assertNotRegex(settlement["signature"], r"[0-9a-fA-F]{64}")

        self.assertFalse(story["registry_checked_during_settlement"])
        self.assertFalse(story["reference_task"]["matches_on_chain_evidence"])
        self.assertEqual(story["reference_task"]["on_chain_evidence"], settlement["evidence"])
        self.assertEqual(story["reconciliation"]["funded_micro_ccd"], 100_000_000)
        self.assertEqual(story["reconciliation"]["settled_micro_ccd"], 25_000_000)
        self.assertEqual(story["reconciliation"]["refunded_micro_ccd"], 75_000_000)
        self.assertEqual(story["reconciliation"]["balance_micro_ccd"], 0)
        self.assertEqual(
            story["reconciliation"]["funded_micro_ccd"],
            story["reconciliation"]["settled_micro_ccd"] + story["reconciliation"]["refunded_micro_ccd"],
        )

        self.assertFalse(registry["enforced_by_mandate_contract"])
        self.assertEqual(registry["registry"]["index"], 12802)
        self.assertTrue(all(role["cis8004_registered"] is False for role in registry["roles"]))
        self.assertNotIn(registry["sample"]["owner_account"], deployment["roles"].values())

        self.assertEqual(module["on_chain_module"], V2_CONTRACT["module"])
        matched = [item for item in module["local_files"] if item["matches_on_chain_module"]]
        self.assertEqual(matched[0]["sha256"], V2_CONTRACT["module"])
        for item in module["local_files"]:
            path = ROOT / item["path"]
            if path.is_file():
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                self.assertEqual(digest, item["sha256"])

        self.assertEqual(live["contract"]["index"], 13269)
        self.assertEqual(live["module"], V2_CONTRACT["module"])
        self.assertEqual(live["balance_micro_ccd"], 0)
        self.assertEqual(live["total_funded"] - live["total_settled"] - live["total_refunded"], 0)
        child = next(item for item in live["mandates"] if item["id"] == 2)
        self.assertTrue(child["closed"])
        self.assertEqual(child["contract_available"], 35_000_000)
        self.assertEqual(child["spendable_available"], 0)

        replay = _load("replay-check.json")
        self.assertTrue(replay["reconciled"])
        self.assertEqual(replay["mismatches"], [])
        self.assertEqual(replay["onchain_balance"], 0)
        self.assertEqual(replay["total_funded"] - replay["total_settled"] - replay["total_refunded"], 0)
        from app.parameters import same_concordium_account

        self.assertTrue(same_concordium_account(replay["registered_aliases"]["worker"], deployment["roles"]["worker"]))
        self.assertTrue(
            same_concordium_account(replay["registered_aliases"]["orchestrator"], deployment["roles"]["orchestrator"])
        )
        import json

        deliverable = _load("historical-deliverable.json")
        artifact = _load("historical-artifact.json")
        canonical = json.dumps(deliverable, sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.sha256(canonical).hexdigest()
        self.assertEqual(digest, settlement["evidence"])
        self.assertEqual(artifact["artifact_sha256"], digest)
        self.assertTrue(artifact["matches_voucher_evidence"])
        self.assertNotIn("signature", json_text(deliverable).lower())

    def test_judge_documents_link_to_files_that_exist(self):
        documents = [
            ROOT / "README.md",
            ROOT / "docs" / "demo.md",
            ROOT / "docs" / "submission.md",
            EVIDENCE / "README.md",
        ]
        for path in documents:
            for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", path.read_text()):
                if target.startswith(("http://", "https://", "#")):
                    continue
                linked = (path.parent / target.split("#", 1)[0]).resolve()
                self.assertTrue(linked.exists(), f"{path.relative_to(ROOT)} -> {target}")


def json_text(value: dict) -> str:
    import json

    return json.dumps(value)
