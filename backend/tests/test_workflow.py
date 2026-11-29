import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datetime import datetime, timedelta, timezone

from app.agents.evaluator import review
from app.agents.orchestrator import run
from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH, ROLES
from app.blockchain.transactions import signable_plan
from app.evidence.artifacts import digest
from app.evidence.verification import matches


class WorkflowTests(unittest.TestCase):
    def test_default_clock_runs(self):
        report = run()
        self.assertFalse(report["chain_submitted"])
        self.assertEqual(report["spent"], 60_000_000)

    def test_five_roles_settle_without_submitting_a_transaction(self):
        report = run(clock=lambda: 1_700_000_000)
        self.assertEqual(report["accounts"], list(ROLES))
        self.assertEqual(len(set(report["accounts"])), 5)
        self.assertFalse(report["chain_submitted"])
        self.assertEqual(report["identity"], "account allowlist, not CIS-8004")
        self.assertTrue(all(step["action"] != "settle" or step["actor"] != EVALUATOR for step in report["steps"]))
        self.assertEqual(
            [step["action"] for step in report["steps"] if step["actor"] == EVALUATOR],
            ["evaluate", "verify artifact", "verify artifact"],
        )
        holders = {mandate["holder"] for mandate in report["mandates"]}
        self.assertEqual(holders, {RESEARCH, DATA, ANALYST})
        self.assertNotIn(OWNER, holders)
        self.assertNotIn(EVALUATOR, holders)
        self.assertEqual(report["spent"], 60_000_000)
        self.assertEqual(report["refunded"], 40_000_000)
        self.assertTrue(any(step["action"] == "close" and "40 CCD" in step["detail"] for step in report["steps"]))
        rejected = [step for step in report["steps"] if not step["ok"]]
        self.assertEqual(len(rejected), 2)
        self.assertIn("not allowlisted", rejected[0]["detail"])
        self.assertIn("budget exceeded", rejected[1]["detail"])

    def test_artifacts_are_hashed_and_cited(self):
        report = run(clock=lambda: 1_700_000_000)
        data, analysis = report["artifacts"]
        self.assertEqual(data["hash"], digest(data["text"]))
        self.assertEqual(analysis["hash"], digest(analysis["text"]))
        self.assertIn(data["hash"], analysis["text"])
        self.assertTrue(any(step["action"] == "settle" and step["actor"] == DATA for step in report["steps"]))
        self.assertTrue(any(step["action"] == "settle" and step["actor"] == ANALYST for step in report["steps"]))

    def test_signable_calls_match_the_contract_rules(self):
        report = run(clock=lambda: 1_700_000_000)
        calls = report["calls"]
        self.assertTrue(all(call["submitted"] is False for call in calls))
        self.assertTrue(calls)
        self.assertTrue(all(not call["authorized"] and call["reason"] == "invalid account" for call in calls))
        settles = [call for call in calls if call["entrypoint"] == "settle"]
        self.assertEqual(settles[0]["parameter"]["cost"], 25_000_000)
        self.assertEqual(settles[1]["parameter"]["cost"], 35_000_000)
        self.assertEqual(len(settles[0]["parameter"]["receipt"]), 32)
        self.assertEqual(len(settles[0]["parameter"]["evidence"]), 32)

    def test_settlement_rejects_evidence_that_does_not_match_the_artifact(self):
        report = run(clock=lambda: 1_700_000_000)
        opened = datetime.fromtimestamp(1_700_000_000, timezone.utc)
        expires = (opened + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        report["artifacts"][0]["hash"] = "11" * 32
        calls = signable_plan(report, expires, opened)
        self.assertTrue(all(call["reason"] == "invalid account" for call in calls))

        text = report["artifacts"][1]["text"]
        evidence = list(bytes.fromhex(digest(text)))
        receipt = list(bytes.fromhex(digest(f"analysis:{digest(text)}")))
        receipt[0] ^= 1
        accepted, reason = matches("analysis", text, evidence, receipt)
        self.assertFalse(accepted)
        self.assertEqual(reason, "receipt does not match the artifact")

    def test_evaluator_rejects_an_uncited_analysis(self):
        accepted, reason = review("25 CCD settled and 75 CCD refunded.", "No source given.", 25_000_000, 35_000_000)
        self.assertFalse(accepted)
        self.assertEqual(reason, "analysis does not cite the data artifact")


if __name__ == "__main__":
    unittest.main()
