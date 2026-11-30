import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.orchestrator import run
from app.blockchain.indexer import normalize_mandate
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

    def test_workflow_emits_unsigned_v2_voucher_requests(self):
        report = run(clock=lambda: 1_700_000_000)
        vouchers = report["vouchers"]
        self.assertEqual(len(vouchers), 2)
        for item in vouchers:
            self.assertEqual(item["entrypoint"], "settleWithVoucher")
            self.assertEqual(item["status"], "awaiting_evaluator_signature")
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

    def test_chain_prefers_grpc_indexer_when_binary_is_present(self):
        fake = {
            "version": "v2",
            "block": "aa" * 32,
            "balance": 0,
            "mandates": [],
            "totals": None,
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
