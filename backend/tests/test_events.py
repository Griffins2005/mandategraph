import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.blockchain.events import authority_from, load_authority, overspend_blocked, parse_status, verified_history
from app.deployment import OWNER, TRANSACTIONS

REGISTER = (
    'Transaction is finalized into block abc with status "success" and cost 8.193581 CCD (964 NRG).\n'
    "sent message to function '\"mandate.registerAgent\"' with parameter:\n"
    f"    '\"{OWNER}\"' and 0.000000 CCD from account '{OWNER}' to contract '<13175, 0>'\n"
)
SETTLE = (
    'Transaction is finalized into block abc with status "success" and cost 13.837292 CCD (1628 NRG).\n'
    "sent message to function '\"mandate.settle\"' with parameter:\n"
    f"    '{json.dumps({'cost': 25000000, 'evidence': [34] + [0] * 31, 'id': 2, 'operation': 1, 'receipt': [17] + [0] * 31})}'\n"
)
REJECT = (
    'Transaction is finalized into block abc with status "rejected" and cost 5.609713 CCD (660 NRG).\n'
    "'delegate' in 'mandate' at {\"index\":13175,\"subindex\":0} failed with code -15\n"
)


class EventTests(unittest.TestCase):
    def test_register_and_settle_become_the_preview_sets(self):
        found = authority_from([REGISTER, SETTLE, REJECT])
        self.assertEqual(found.agents, frozenset({OWNER}))
        self.assertEqual(found.receipts, frozenset({(17,) + (0,) * 31}))

    def test_rejected_delegate_is_not_added_to_either_set(self):
        parsed = parse_status(REJECT)
        self.assertEqual(parsed["entrypoint"], "delegate")
        self.assertEqual(parsed["code"], -15)
        self.assertTrue(overspend_blocked(REJECT))
        self.assertFalse(overspend_blocked(REJECT.replace("-15", "-14")))

    def test_loader_uses_the_supplied_statuses(self):
        texts = {"registerAgent": REGISTER, "settle": SETTLE}

        def fetch(tx_hash: str) -> str:
            self.assertEqual(len(tx_hash), 64)
            return texts["settle"] if texts["settle"] and tx_hash.startswith("90ba") else texts["registerAgent"]

        found = load_authority(fetch)
        self.assertEqual(found.agents, frozenset({OWNER}))
        self.assertEqual(len(found.receipts), 1)

    def test_history_replaces_the_catalog_fee_with_the_node_cost(self):
        def fetch(tx_hash: str) -> str:
            recorded = next(item for item in TRANSACTIONS if item["hash"] == tx_hash)
            status = "success" if recorded["ok"] else "rejected"
            reject = "" if recorded["ok"] else "'delegate' in 'mandate' failed with code -15\n"
            return f'Transaction is finalized into block abc with status "{status}" and cost 1.250000 CCD.\n{reject}'

        rows = verified_history(fetch)
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["detail"], "1.250000 CCD")
        self.assertTrue(rows[0]["ok"])
        self.assertEqual(rows[0]["summary"], "Module deployed")
        overspend = next(row for row in rows if row["hash"].startswith("a819"))
        self.assertFalse(overspend["ok"])
        self.assertEqual(overspend["detail"], "code -15 · 1.250000 CCD")

    def test_history_flags_a_status_that_contradicts_the_record(self):
        rows = verified_history(
            lambda _tx: 'Transaction is finalized into block abc with status "rejected" and cost 1.000000 CCD.\n'
        )
        self.assertFalse(rows[0]["ok"])
        self.assertEqual(rows[0]["detail"], "status did not match the recorded transaction")


if __name__ == "__main__":
    unittest.main()
