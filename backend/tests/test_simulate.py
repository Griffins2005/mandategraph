import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.blockchain.simulate import ccd_amount, invocation, parse_invocation

CLOSE_REJECTED = """
Invocation resulted in failure:
 - Energy used: 388 NRG
 - Reason: 'close' in 'mandate' at {"index":13175,"subindex":0} failed with code -21
 - Error value:
      {
          "AlreadyRevoked": []
      }
.
"""
REGISTER_DECODED = """
Error: Could not decode parameters from file 'agent.json' as JSON:
       Error in $: Base 58 checksum invalid.
       In "not-an-account".
"""
MANDATE_OK = """
Invocation resulted in success:
 - Energy used: 392 NRG
 - Return value:
      {"closed": true}
.
"""


class SimulationTests(unittest.TestCase):
    def test_close_uses_the_mandate_id_as_the_parameter(self):
        entrypoint, parameter, amount = invocation("/closures", {"mandate_id": 2})
        self.assertEqual(entrypoint, "close")
        self.assertEqual(parameter, "2\n")
        self.assertEqual(amount, "0.000000")

    def test_root_budget_is_the_ccd_sent_with_the_call(self):
        entrypoint, parameter, amount = invocation(
            "/roots",
            {"holder": "a", "scope": 3, "budget": 1_000_000, "expires": "2027-01-01T00:00:00Z"},
        )
        self.assertEqual(entrypoint, "createRoot")
        self.assertEqual(amount, "1.000000")
        self.assertNotIn("budget", json.loads(parameter))
        self.assertEqual(ccd_amount(75_500_000), "75.500000")

    def test_failure_uses_the_contract_error_name(self):
        parsed = parse_invocation(CLOSE_REJECTED)
        self.assertFalse(parsed["allowed"])
        self.assertEqual(parsed["reason"], "already revoked · code -21")

    def test_a_bad_account_is_rejected_before_the_node_runs_it(self):
        parsed = parse_invocation(REGISTER_DECODED)
        self.assertFalse(parsed["allowed"])
        self.assertEqual(parsed["reason"], "invalid account")
        self.assertFalse(parsed["reached_node"])

    def test_success_is_accepted(self):
        parsed = parse_invocation(MANDATE_OK)
        self.assertTrue(parsed["allowed"])
        self.assertEqual(parsed["reason"], "simulation accepted")


if __name__ == "__main__":
    unittest.main()
