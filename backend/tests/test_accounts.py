import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.orchestrator import run
from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH
from app.blockchain.accounts import alias_collisions, load_bindings
from app.blockchain.executor import prepare
from app.blockchain.finality import returned_id
from app.blockchain.signer import signature_request
from app.blockchain.transactions import signable_plan
from app.parameters import account_address, encode_concordium_account, same_concordium_account


def address(mark: int, alias: int = 0) -> str:
    raw = bytes([mark]) + (b"\x22" * 28) + alias.to_bytes(3, "big")
    return encode_concordium_account(raw)


BOUND = {
    OWNER: address(1),
    RESEARCH: address(2),
    DATA: address(3),
    ANALYST: address(4),
    EVALUATOR: address(5),
}


class AccountBindingTests(unittest.TestCase):
    def test_an_empty_file_leaves_every_role_unbound(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "accounts.local.json"
            path.write_text("")
            rows = load_bindings(path=path, env={})
        self.assertEqual([row["bound"] for row in rows], [False, False, False, False, False])

    def test_a_missing_file_leaves_every_role_unbound(self):
        rows = load_bindings(path=Path("/tmp/mandategraph-no-such-accounts.json"), env={})
        self.assertEqual([row["bound"] for row in rows], [False, False, False, False, False])

    def test_environment_overrides_the_local_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "accounts.local.json"
            path.write_text(json.dumps({"owner": address(8), "research": "not-an-account"}))
            rows = load_bindings(path=path, env={"MANDATEGRAPH_ACCOUNT_OWNER": address(9)})
        by_role = {row["role"]: row for row in rows}
        self.assertEqual(by_role["owner"]["address"], address(9))
        self.assertFalse(by_role["research"]["bound"])
        self.assertFalse(by_role["data"]["bound"])

    def test_base58check_rejects_bad_checksum_and_detects_concordium_alias_collisions(self):
        # Bad checksum 50-char Base58 string must be rejected.
        self.assertFalse(account_address("3" * 50))
        # Real testnet account passes Base58Check.
        self.assertTrue(account_address("3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg"))
        # Two distinct valid Base58Check addresses differing only in bytes 29..32 are aliases!
        a0 = address(10, alias=0)
        a1 = address(10, alias=999)
        self.assertNotEqual(a0, a1)
        self.assertTrue(same_concordium_account(a0, a1))
        rows = load_bindings(
            path=Path("/tmp/nonexistent-accounts.json"),
            env={"MANDATEGRAPH_ACCOUNT_OWNER": a0, "MANDATEGRAPH_ACCOUNT_EVALUATOR": a1},
        )
        self.assertEqual(alias_collisions(rows), [("owner", "evaluator")])

    def test_bound_accounts_are_ready_for_a_signature_and_are_not_submitted(self):
        report = run(clock=lambda: 1_700_000_000)
        opened = datetime.fromtimestamp(1_700_000_000, timezone.utc)
        expires = (opened + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        prepared = prepare(signable_plan(report, expires, opened, BOUND))
        self.assertTrue(all(call["submitted"] is False and call["signed"] is False for call in prepared))
        waiting = [call for call in prepared if call["awaiting_signature"]]
        blocked = [call for call in prepared if not call["authorized"]]
        self.assertEqual(len(waiting), 8)
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0]["reason"], "budget exceeded")
        self.assertEqual({call["role"] for call in waiting if call["entrypoint"] == "settle"}, {EVALUATOR})
        self.assertTrue(all(call["signer"] == BOUND[call["role"]] or call["entrypoint"] == "registerAgent" for call in waiting))

    def test_a_bound_plan_rejects_evidence_that_does_not_match_the_artifact(self):
        report = run(clock=lambda: 1_700_000_000)
        opened = datetime.fromtimestamp(1_700_000_000, timezone.utc)
        expires = (opened + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        report["artifacts"][0]["hash"] = "11" * 32
        calls = signable_plan(report, expires, opened, BOUND)
        settle = next(call for call in calls if call["entrypoint"] == "settle")
        self.assertFalse(settle["authorized"])
        self.assertEqual(settle["reason"], "evidence does not match the artifact")

    def test_an_already_submitted_call_is_refused(self):
        with self.assertRaises(RuntimeError):
            signature_request({"authorized": True, "submitted": True, "reason": "authorized"})

    def test_a_successful_return_value_is_the_mandate_id(self):
        text = "Invocation resulted in success:\n - Return value:\n4\n"
        self.assertEqual(returned_id(text), 4)
        rejected = 'Transaction status "rejected".\n Return value:\n4\n'
        self.assertIsNone(returned_id(rejected))


if __name__ == "__main__":
    unittest.main()
