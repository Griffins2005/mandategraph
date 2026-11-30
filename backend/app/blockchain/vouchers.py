"""Canonical v2 SettlementVoucher binary encoding matching `contracts/mandate/src/settlement.rs`.

The on-chain `settleWithVoucher` entrypoint verifies evaluator signatures over:
    b"MANDATEGRAPH:V2\\0" || serial(SettlementVoucher)

where `serial(SettlementVoucher)` uses Concordium little-endian serialization:
    contract.index    : u64 (LE, 8 bytes)
    contract.subindex : u64 (LE, 8 bytes)
    mandate_id        : u64 (LE, 8 bytes)
    operation         : u32 (LE, 4 bytes)
    cost              : u64 (LE, 8 bytes)
    receipt           : [u8; 32] (32 bytes)
    evidence          : [u8; 32] (32 bytes)
    claim_deadline    : u64 timestamp millis (LE, 8 bytes)
Total signing payload length: 16 + 108 = 124 bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import struct

VOUCHER_DOMAIN = b"MANDATEGRAPH:V2\x00"
VOUCHER_PAYLOAD_BYTES = 124


def _check_u64(value: int, name: str) -> int:
    if type(value) is not int or value < 0 or value >= (1 << 64):
        raise ValueError(f"{name} must be an unsigned 64-bit integer")
    return value


def _check_u32(value: int, name: str) -> int:
    if type(value) is not int or value < 0 or value >= (1 << 32):
        raise ValueError(f"{name} must be an unsigned 32-bit integer")
    return value


def _check_bytes32(value: bytes, name: str) -> bytes:
    if not isinstance(value, (bytes, bytearray)) or len(value) != 32:
        raise ValueError(f"{name} must be exactly 32 bytes")
    if value == b"\x00" * 32:
        raise ValueError(f"{name} must be non-zero")
    return bytes(value)


def iso_to_millis(iso_timestamp: str) -> int:
    dt = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(round(dt.timestamp() * 1000))


def millis_to_iso(millis: int) -> str:
    _check_u64(millis, "claim_deadline_ms")
    dt = datetime.fromtimestamp(millis / 1000.0, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class SettlementVoucher:
    contract_index: int
    contract_subindex: int
    mandate_id: int
    operation: int
    cost: int
    receipt: bytes
    evidence: bytes
    claim_deadline_ms: int

    def __post_init__(self) -> None:
        _check_u64(self.contract_index, "contract_index")
        _check_u64(self.contract_subindex, "contract_subindex")
        _check_u64(self.mandate_id, "mandate_id")
        _check_u32(self.operation, "operation")
        _check_u64(self.cost, "cost")
        if self.cost <= 0:
            raise ValueError("cost must be positive")
        _check_bytes32(self.receipt, "receipt")
        _check_bytes32(self.evidence, "evidence")
        _check_u64(self.claim_deadline_ms, "claim_deadline_ms")

    def serial_bytes(self) -> bytes:
        """Exact Concordium `Serial` encoding of `SettlementVoucher` (108 bytes)."""
        return (
            struct.pack(
                "<QQQIQ",
                self.contract_index,
                self.contract_subindex,
                self.mandate_id,
                self.operation,
                self.cost,
            )
            + self.receipt
            + self.evidence
            + struct.pack("<Q", self.claim_deadline_ms)
        )

    def signing_bytes(self) -> bytes:
        """Domain-separated 124-byte message signed by the mandate's evaluator account."""
        payload = VOUCHER_DOMAIN + self.serial_bytes()
        assert len(payload) == VOUCHER_PAYLOAD_BYTES
        return payload

    def to_contract_json(self) -> dict:
        """JSON parameter structure matching `SettlementVoucher` schema."""
        return {
            "contract": {
                "index": self.contract_index,
                "subindex": self.contract_subindex,
            },
            "mandate_id": self.mandate_id,
            "operation": self.operation,
            "cost": self.cost,
            "receipt": list(self.receipt),
            "evidence": list(self.evidence),
            "claim_deadline": millis_to_iso(self.claim_deadline_ms),
        }

    def signing_request(self, evaluator: str, submitter: str) -> dict:
        """Unsigned request bundle for external evaluator signing (never reads keys)."""
        return {
            "entrypoint": "settleWithVoucher",
            "status": "awaiting_evaluator_signature",
            "evaluator": evaluator,
            "submitter": submitter,
            "submitted": False,
            "domain": VOUCHER_DOMAIN.decode("ascii"),
            "signing_bytes_hex": self.signing_bytes().hex(),
            "voucher": self.to_contract_json(),
        }
