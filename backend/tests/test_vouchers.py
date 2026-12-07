import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.orchestrator import run
from app.blockchain.indexer import normalize_mandate
from app.blockchain.simulate import invocation
from app.blockchain.transactions import signable_plan, voucher_plan, vouchers_from_snapshot
from app.blockchain.vouchers import (
    VOUCHER_DOMAIN,
    VOUCHER_PAYLOAD_BYTES,
    SettlementVoucher,
    iso_to_millis,
    millis_to_iso,
)
import app.chain as chain


GOLDEN_VOUCHER_HEX = (
    "4d414e4441544547524150483a563200"
    + "0200000000000000"
    + "7733000000000000"
    + "0000000000000000"
    + "0200000000000000"
    + "01000000"
    + "40787d0100000000"
    + ("11" * 32)
    + ("22" * 32)
    + "00505c18a3010000"
)


class VoucherAndIndexerTests(unittest.TestCase):
    def test_voucher_signing_bytes_match_rust_golden_vector(self):
        voucher = SettlementVoucher(
            contract_index=13175,
            contract_subindex=0,
            mandate_id=2,
            operation=1,
            cost=25_000_000,
            receipt=bytes([0x11] * 32),
            evidence=bytes([0x22] * 32),
            claim_deadline_ms=1_800_000_000_000,
        )
        raw = voucher.signing_bytes()
        self.assertEqual(len(raw), VOUCHER_PAYLOAD_BYTES)
        self.assertTrue(raw.startswith(VOUCHER_DOMAIN))
        self.assertEqual(raw.hex(), GOLDEN_VOUCHER_HEX)
        self.assertEqual(millis_to_iso(1_800_000_000_000), "2027-01-15T08:00:00Z")
        self.assertEqual(iso_to_millis("2027-01-15T08:00:00Z"), 1_800_000_000_000)

    def test_voucher_millisecond_timestamp_roundtrip_is_byte_identical(self):
        deadline_iso = "2026-12-09T23:59:00.123Z"
        deadline_ms = iso_to_millis(deadline_iso)
        self.assertEqual(deadline_ms % 1000, 123)
        self.assertEqual(millis_to_iso(deadline_ms), deadline_iso)

        original = SettlementVoucher(
            contract_index=14001,
            contract_subindex=0,
            mandate_id=7,
            operation=2,
            cost=35_000_000,
            receipt=bytes([0xAB] * 32),
            evidence=bytes([0xCD] * 32),
            claim_deadline_ms=deadline_ms,
        )
        as_json = original.to_contract_json()
        self.assertEqual(as_json["claim_deadline"], deadline_iso)
        reconstructed = SettlementVoucher.from_contract_json(as_json)
        self.assertEqual(reconstructed, original)
        self.assertEqual(reconstructed.signing_bytes(), original.signing_bytes())

    def test_sub_millisecond_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            iso_to_millis("2026-12-09T23:59:00.1234Z")

    def test_voucher_rejects_invalid_fields(self):
        base = dict(
            contract_index=13175,
            contract_subindex=0,
            mandate_id=2,
            operation=1,
            cost=25_000_000,
            receipt=bytes([0x11] * 32),
            evidence=bytes([0x22] * 32),
            claim_deadline_ms=1_800_000_000_000,
        )
        with self.assertRaises(ValueError):
            SettlementVoucher(**{**base, "cost": 0})
        with self.assertRaises(ValueError):
            SettlementVoucher(**{**base, "receipt": b"\x00" * 32})
        with self.assertRaises(ValueError):
            SettlementVoucher(**{**base, "evidence": b"\x11" * 31})
        with self.assertRaises(ValueError):
            SettlementVoucher(**{**base, "operation": 1 << 32})

    def test_voucher_refuses_targeting_v1_contract(self):
        report = run(clock=lambda: 1_700_000_000)
        with self.assertRaises(ValueError):
            voucher_plan(report, "2026-12-09T23:59:00.123Z", contract_version="v1")

        v1_snap = chain.Snapshot(balance=0, mandates=[], block="aa" * 32, version="v1")
        with self.assertRaises(ValueError):
            vouchers_from_snapshot(
                v1_snap,
                [],
                "2026-12-09T23:59:00.123Z",
                contract_index=13175,
            )

    def test_vouchers_from_finalized_v2_snapshot_uses_real_mandate_ids(self):
        v2_snap = chain.Snapshot(
            balance=60_000_000,
            block="bb" * 32,
            version="v2",
            source="grpc-v2-indexer",
            contract_index=14001,
            totals={"network_id": 2},
            mandates=[
                {
                    "id": 7,
                    "parent": 5,
                    "issuer": "orch_addr",
                    "holder": "worker_a",
                    "evaluator": "eval_official",
                    "scope": 1,
                    "budget": 25_000_000,
                    "spent": 0,
                    "refunded": 0,
                    "allocated": 0,
                    "available": 25_000_000,
                    "expires": "2026-12-30T00:00:00Z",
                    "delegable": False,
                    "revoked": False,
                    "closed": False,
                },
                {
                    "id": 12,
                    "parent": 5,
                    "issuer": "orch_addr",
                    "holder": "worker_b",
                    "evaluator": "eval_official",
                    "scope": 2,
                    "budget": 35_000_000,
                    "spent": 0,
                    "refunded": 0,
                    "allocated": 0,
                    "available": 35_000_000,
                    "expires": "2026-12-30T00:00:00Z",
                    "delegable": False,
                    "revoked": False,
                    "closed": False,
                },
            ],
        )
        vouchers = vouchers_from_snapshot(
            v2_snap,
            [
                {
                    "mandate_id": 7,
                    "operation": 1,
                    "cost": 25_000_000,
                    "receipt_hex": "11" * 32,
                    "evidence_hex": "22" * 32,
                },
                {
                    "mandate_id": 12,
                    "operation": 2,
                    "cost": 35_000_000,
                    "receipt_hex": "33" * 32,
                    "evidence_hex": "44" * 32,
                },
            ],
            "2026-12-09T23:59:00.123Z",
            contract_index=14001,
        )
        self.assertEqual([v["voucher"]["mandate_id"] for v in vouchers], [7, 12])
        self.assertEqual([v["submitter"] for v in vouchers], ["worker_a", "worker_b"])
        self.assertTrue(all(v["evaluator"] == "eval_official" and not v["preview_only"] for v in vouchers))
        self.assertEqual(vouchers[0]["voucher"]["claim_deadline"], "2026-12-09T23:59:00.123Z")

        # Overspending a finalized mandate is rejected before constructing a voucher.
        with self.assertRaises(ValueError):
            vouchers_from_snapshot(
                v2_snap,
                [
                    {
                        "mandate_id": 7,
                        "operation": 1,
                        "cost": 25_000_001,
                        "receipt_hex": "55" * 32,
                        "evidence_hex": "66" * 32,
                    }
                ],
                "2026-12-09T23:59:00.123Z",
                contract_index=14001,
            )

    def test_v2_parameter_serialization_in_transactions_and_simulate(self):
        report = run(clock=lambda: 1_700_000_000)
        opened = datetime.fromtimestamp(1_700_000_000, timezone.utc)
        calls = signable_plan(report, "2027-01-01T00:00:00Z", opened, protocol_version="v2", claim_grace_ms=45_000)
        root_call = next(c for c in calls if c["entrypoint"] == "createRoot")
        del_call = next(c for c in calls if c["entrypoint"] == "delegate")
        self.assertEqual(root_call["parameter"]["claim_grace_ms"], 45_000)
        self.assertIn("evaluator", root_call["parameter"])
        self.assertEqual(del_call["parameter"]["claim_grace_ms"], 45_000)
        self.assertIn("evaluator", del_call["parameter"])

        # Simulator v2 mode includes evaluator + claim_grace_ms and supports /vouchers.
        ep, raw_json, _ = invocation(
            "/roots",
            {
                "holder": "holder_a",
                "scope": 3,
                "budget": 100_000_000,
                "expires": "2027-01-01T00:00:00Z",
                "evaluator": "eval_a",
                "claim_grace_ms": 15_000,
            },
            version="v2",
        )
        self.assertEqual(ep, "createRoot")
        parsed = json.loads(raw_json)
        self.assertEqual(parsed["evaluator"], {"Some": ["eval_a"]})
        self.assertEqual(parsed["claim_grace_ms"], 15_000)

        with self.assertRaises(ValueError):
            invocation("/vouchers", {"voucher": {}, "signatures": {}}, version="v1")
        ep_v, _, _ = invocation("/vouchers", {"voucher": {}, "signatures": {}}, version="v2")
        self.assertEqual(ep_v, "settleWithVoucher")

    def test_workflow_emits_unsigned_v2_voucher_requests_without_targeting_v1(self):
        report = run(clock=lambda: 1_700_000_000)
        vouchers = report["vouchers"]
        self.assertEqual(len(vouchers), 2)
        for item in vouchers:
            self.assertEqual(item["entrypoint"], "settleWithVoucher")
            self.assertEqual(item["status"], "awaiting_evaluator_signature")
            self.assertEqual(item["target_contract_version"], "v2")
            self.assertNotEqual(item["voucher"]["contract"]["index"], 13175)
            self.assertFalse(item["submitted"])
            self.assertEqual(len(bytes.fromhex(item["signing_bytes_hex"])), VOUCHER_PAYLOAD_BYTES)

    def test_normalize_mandate_handles_v2_fields(self):
        m = normalize_mandate(
            {
                "id": 1,
                "parent": None,
                "issuer": "owner",
                "holder": "agent",
                "evaluator": "eval",
                "scope": 3,
                "budget": "100000000",
                "spent": "25000000",
                "refunded": "75000000",
                "allocated": "0",
                "available": "0",
                "active_children": 0,
                "expires": "2027-01-15T08:00:00Z",
                "claim_grace_ms": 5000,
                "delegable": True,
                "revoked": True,
                "revoked_at": "2026-12-01T00:00:00Z",
                "closed": True,
            }
        )
        self.assertEqual(m["spent"], 25_000_000)
        self.assertEqual(m["refunded"], 75_000_000)
        self.assertEqual(m["available"], 0)
        self.assertEqual(m["evaluator"], "eval")
        self.assertEqual(m["claim_grace_ms"], 5000)
        closed_child = normalize_mandate(
            {
                "id": 2,
                "parent": 1,
                "issuer": "orch",
                "holder": "worker",
                "scope": 1,
                "budget": "60000000",
                "spent": "25000000",
                "refunded": "0",
                "allocated": "0",
                "available": "35000000",
                "expires": "2027-01-05T19:24:40Z",
                "delegable": False,
                "revoked": False,
                "closed": True,
            }
        )
        self.assertEqual(closed_child["spent"], 25_000_000)
        self.assertEqual(closed_child["available"], 0)

    def test_chain_prefers_grpc_indexer_when_binary_is_present(self):
        from app.deployment import V2_DEPLOYMENT

        fake = {
            "version": "v2",
            "module": V2_DEPLOYMENT.module_ref,
            "contract": {"index": V2_DEPLOYMENT.contract_index, "subindex": 0},
            "block": "aa" * 32,
            "balance": 0,
            "mandates": [],
            "totals": {"network_id": V2_DEPLOYMENT.network_id},
            "source": "grpc-v2-indexer",
        }
        with (
            patch("app.blockchain.indexer.find_binary", return_value=Path("/tmp/fake-indexer")),
            patch("app.blockchain.indexer.fetch_snapshot", return_value=fake),
        ):
            snap = chain._read_snapshot()
        self.assertEqual(snap.source, "grpc-v2-indexer")
        self.assertEqual(snap.version, "v2")
        self.assertEqual(snap.block, "aa" * 32)


if __name__ == "__main__":
    unittest.main()
