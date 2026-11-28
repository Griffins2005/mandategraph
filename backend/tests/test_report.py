import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.main import app, current_settlement_text
from app.report import ACCOUNT, review_settlement

RECEIPT = [17] + [0] * 31
EVIDENCE = [34] + [0] * 31


def status(cost=25_000_000, paid="25.000000", receipt=None, evidence=None, account=ACCOUNT):
    body = {
        "cost": cost,
        "evidence": EVIDENCE if evidence is None else evidence,
        "id": 2,
        "operation": 1,
        "receipt": RECEIPT if receipt is None else receipt,
    }
    return (
        'Transaction is finalized with status "success".\n'
        f"transferred {paid} CCD from contract '<13175, 0>' to account '{account}'\n"
        f"sent message to function '\"mandate.settle\"' with parameter:\n    '{json.dumps(body)}'\n"
    )


class ReportTests(unittest.TestCase):
    def test_recorded_settlement_is_accepted_by_both_agents(self):
        report = review_settlement(status())
        self.assertTrue(report["ok"], report)
        self.assertEqual([agent["ok"] for agent in report["agents"]], [True, True])
        self.assertEqual(report["settlement"]["evidence"][:2], "22")
        self.assertEqual(report["settlement"]["receipt"][:2], "11")

    def test_primary_rejects_a_transfer_that_does_not_match_the_cost(self):
        report = review_settlement(status(paid="10.000000"))
        self.assertFalse(report["agents"][0]["ok"])
        self.assertTrue(report["agents"][1]["ok"])
        self.assertFalse(report["ok"])

    def test_subcontractor_rejects_swapped_evidence(self):
        report = review_settlement(status(evidence=[99] + [0] * 31))
        self.assertTrue(report["agents"][0]["ok"])
        self.assertFalse(report["agents"][1]["ok"])

    def test_evidence_endpoint_reviews_the_supplied_transaction(self):
        app.dependency_overrides[current_settlement_text] = status
        try:
            response = TestClient(app).get("/evidence")
        finally:
            app.dependency_overrides.clear()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])


if __name__ == "__main__":
    unittest.main()
