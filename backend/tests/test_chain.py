import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.chain as chain
from app.chain import Snapshot, _read_snapshot, finalized_block, graph_payload, parse_balance

STATUS = """
Best block:                  890b6bd1a383f1cbba43247d10b9025a24068cb3cb4b29f760b569008cbcdbc5
Last finalized block:        C1B0F967E34C8CE295C7889307599B2C077B43B8CA8057B40F7518E94DF3A578
Last finalized block height: 51426519
"""


class ChainReadTests(unittest.TestCase):
    def test_finalized_block_is_one_hash(self):
        self.assertEqual(
            finalized_block(STATUS),
            "c1b0f967e34c8ce295c7889307599b2c077b43b8ca8057b40f7518e94df3a578",
        )

    def test_finalized_block_rejects_a_short_token(self):
        with self.assertRaises(ValueError):
            finalized_block("Last finalized block: abc\n")

    def test_reads_share_one_block_and_a_private_parameter_file(self):
        paths = []

        def run(args):
            if "consensus" in args and "status" in args:
                return STATUS
            if "show" in args:
                self.assertIn("c1b0f967e34c8ce295c7889307599b2c077b43b8ca8057b40f7518e94df3a578", args)
                return "Balance: 0.000000 CCD\n"
            parameter = Path(args[args.index("--parameter-json") + 1])
            paths.append(parameter)
            self.assertNotIn("contracts", parameter.parts)
            self.assertEqual(args[args.index("--block") + 1], "c1b0f967e34c8ce295c7889307599b2c077b43b8ca8057b40f7518e94df3a578")
            if parameter.read_text() == "1\n":
                return json.dumps(
                    {
                        "budget": 100,
                        "spent": 0,
                        "allocated": 0,
                        "parent": None,
                        "issuer": "owner",
                        "holder": "owner",
                        "scope": 3,
                        "expires": "2026-12-28T20:39:16Z",
                        "delegable": True,
                        "revoked": False,
                        "closed": False,
                    }
                )
            return "UnknownMandate"

        with tempfile.TemporaryDirectory() as directory:
            fake_schema = Path(directory) / "schema.bin"
            fake_schema.write_bytes(b"\x00")
            from dataclasses import replace

            from app.deployment import load_deployment

            snapshot = _read_snapshot(run, deployment=replace(load_deployment(), schema_path=fake_schema))
        self.assertEqual(snapshot.balance, 0)
        self.assertEqual(len(snapshot.mandates), 1)
        self.assertEqual(paths[0], paths[1])
        self.assertFalse(paths[0].exists())

    def test_graph_amounts_stay_decimal_strings(self):
        snapshot = Snapshot(
            balance=100_000_000,
            block="ab" * 32,
            mandates=[
                {
                    "id": 1,
                    "budget": 100_000_000,
                    "spent": 25_000_000,
                    "allocated": 0,
                    "available": 75_000_000,
                }
            ],
        )
        payload = graph_payload(snapshot)
        self.assertEqual(payload["balance"], "100000000")
        self.assertEqual(payload["mandates"][0]["spent"], "25000000")
        self.assertEqual(payload["block"], "ab" * 32)
        self.assertEqual(payload["contract"]["index"], 13175)
        self.assertEqual(len(payload["receipts"]), 10)

    def test_v2_snapshot_keeps_its_own_contract_and_receipts(self):
        snapshot = Snapshot(
            balance=0,
            block="cd" * 32,
            contract_index=13269,
            module="bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598",
            version="v2",
            mandates=[],
        )
        payload = graph_payload(snapshot)
        self.assertEqual(payload["contract"]["index"], 13269)
        self.assertEqual(payload["version"], "v2")
        self.assertEqual(payload["receipts"][6]["detail"], "BudgetExceeded · code -18 · 7.815114 CCD")
        self.assertEqual(len(payload["receipts"]), 14)

    def test_closed_mandate_has_no_spendable_balance(self):
        from app.chain import normalize

        closed_child = normalize(
            2,
            {
                "budget": 60_000_000,
                "settled": 25_000_000,
                "refunded": 0,
                "allocated": 0,
                "parent": {"Some": [1]},
                "issuer": "orch",
                "holder": "worker",
                "evaluator": "eval",
                "scope": 1,
                "expires": "2027-01-05T19:24:40Z",
                "delegable": False,
                "revoked": False,
                "closed": True,
            },
        )
        self.assertEqual(closed_child["available"], 0)
        self.assertEqual(closed_child["spent"], 25_000_000)
        self.assertEqual(closed_child["refunded"], 0)
        open_root = normalize(
            1,
            {
                "budget": 100,
                "spent": 0,
                "allocated": 0,
                "parent": None,
                "issuer": "owner",
                "holder": "owner",
                "scope": 3,
                "expires": "2026-12-28T20:39:16Z",
                "delegable": True,
                "revoked": False,
                "closed": False,
            },
        )
        self.assertEqual(open_root["available"], 100)
        self.assertEqual(open_root["refunded"], 0)

    def test_a_second_read_within_twenty_seconds_is_cached(self):
        import app.chain as chain

        calls = {"n": 0}

        def fake_read(run=None):
            calls["n"] += 1
            return Snapshot(balance=0, mandates=[], block="cd" * 32)

        original = chain._read_snapshot
        chain._cached = None
        chain._cached_at = 0.0
        chain._read_snapshot = fake_read
        try:
            first = chain.load_snapshot()
            second = chain.load_snapshot()
        finally:
            chain._read_snapshot = original
            chain._cached = None
            chain._cached_at = 0.0
        self.assertFalse(first.cached)
        self.assertTrue(second.cached)
        self.assertEqual(second.block, "cd" * 32)
        self.assertEqual(calls["n"], 1)

    def test_balance_uses_integer_microccd(self):
        self.assertEqual(parse_balance("Balance: 0.000000 CCD\n"), 0)
        self.assertEqual(parse_balance("Balance: 75.500000 CCD\n"), 75_500_000)

    def test_a_failed_live_read_stays_on_recorded_v2(self):
        def boom(run=None, deployment=None):
            raise RuntimeError("node down")

        original = chain._read_snapshot
        chain._cached = None
        chain._cached_at = 0.0
        chain._read_snapshot = boom
        try:
            snapshot = chain.load_snapshot()
        finally:
            chain._read_snapshot = original
            chain._cached = None
            chain._cached_at = 0.0
        self.assertEqual(snapshot.contract_index, 13269)
        self.assertEqual(snapshot.source, "recorded-v2")
        self.assertIn("node down", snapshot.note)
        payload = graph_payload(snapshot)
        self.assertIn("dcontractAddressIndex=13269", payload["explorer"])
        self.assertNotIn("13175", payload["explorer"])
        hashes = {item["hash"] for item in payload["receipts"]}
        self.assertIn("5c5a9f618e45abf01d42580388a4d34290a26d0b503ad0a4c2fb9ad962b9ea1d", hashes)
        self.assertNotIn("a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4", hashes)

    def test_a_deployment_mismatch_is_not_replaced_with_recorded_evidence(self):
        from app.deployment import DeploymentMismatchError

        def mismatch(run=None, deployment=None):
            raise DeploymentMismatchError("module mismatch")

        original = chain._read_snapshot
        chain._cached = None
        chain._cached_at = 0.0
        chain._read_snapshot = mismatch
        try:
            with self.assertRaises(DeploymentMismatchError):
                chain.load_snapshot()
        finally:
            chain._read_snapshot = original
            chain._cached = None
            chain._cached_at = 0.0


if __name__ == "__main__":
    unittest.main()
