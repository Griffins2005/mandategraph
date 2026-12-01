"""Canonical v2 SettlementVoucher binary encoding matching `contracts/mandate/src/settlement.rs`.

The on-chain `settleWithVoucher` entrypoint verifies evaluator signatures over:
    b"MANDATEGRAPH:V2\\0" || serial(SettlementVoucher)

where `serial(SettlementVoucher)` uses Concordium little-endian serialization:
    network_id        : u64 (LE, 8 bytes; 1 = mainnet, 2 = testnet, 0 = local)
    contract.index    : u64 (LE, 8 bytes)
    contract.subindex : u64 (LE, 8 bytes)
    mandate_id        : u64 (LE, 8 bytes)
    operation         : u32 (LE, 4 bytes)
    cost              : u64 (LE, 8 bytes)
    receipt           : [u8; 32] (32 bytes)
    evidence          : [u8; 32] (32 bytes)
    claim_deadline    : u64 timestamp millis (LE, 8 bytes)
Total signing payload length: 16 + 116 = 132 bytes.
"""

from __future__ import annotations

from calendar import timegm
from dataclasses import dataclass
from datetime import datetime, timezone
import re
import struct

VOUCHER_DOMAIN = b"MANDATEGRAPH:V2\x00"
VOUCHER_PAYLOAD_BYTES = 132
NETWORK_LOCAL = 0
NETWORK_MAINNET = 1
NETWORK_TESTNET = 2

_ISO_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$"
)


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
    """Exact integer ISO-8601 -> UTC millisecond conversion with zero float rounding."""
    match = _ISO_RE.fullmatch(iso_timestamp.strip())
    if match is None:
        raise ValueError(f"invalid ISO-8601 timestamp: {iso_timestamp!r}")
    year, month, day, hour, minute, second, frac, tz = match.groups()
    # Validate calendar date via datetime (rejects Feb 30, month 13, etc.).
    dt = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second), tzinfo=timezone.utc)
    secs = timegm(dt.utctimetuple())
    if tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        off_h, off_m = int(tz[1:3]), int(tz[4:6])
        secs -= sign * (off_h * 3600 + off_m * 60)
    ms = 0
    if frac:
        if len(frac) > 3 and any(ch != "0" for ch in frac[3:]):
            raise ValueError(f"sub-millisecond precision not supported by Concordium Timestamp: {iso_timestamp!r}")
        ms = int((frac + "000")[:3])
    total = secs * 1000 + ms
    if total < 0:
        raise ValueError(f"timestamp before Unix epoch: {iso_timestamp!r}")
    return total


def millis_to_iso(millis: int) -> str:
    """Exact integer UTC milliseconds -> RFC-3339 string preserving millisecond precision."""
    _check_u64(millis, "claim_deadline_ms")
    secs, ms = divmod(millis, 1000)
    dt = datetime.fromtimestamp(secs, tz=timezone.utc)
    base = dt.strftime("%Y-%m-%dT%H:%M:%S")
    return f"{base}.{ms:03d}Z" if ms else f"{base}Z"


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
    network_id: int = NETWORK_TESTNET

    def __post_init__(self) -> None:
        _check_u64(self.network_id, "network_id")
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
        """Exact Concordium `Serial` encoding of `SettlementVoucher` (116 bytes)."""
        return (
            struct.pack(
                "<QQQQIQ",
                self.network_id,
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
        """Domain-separated 132-byte message signed by the mandate's evaluator account."""
        payload = VOUCHER_DOMAIN + self.serial_bytes()
        assert len(payload) == VOUCHER_PAYLOAD_BYTES
        return payload

    def to_contract_json(self) -> dict:
        """JSON parameter structure matching `SettlementVoucher` schema."""
        return {
            "network_id": self.network_id,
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

    @classmethod
    def from_contract_json(cls, data: dict) -> "SettlementVoucher":
        """Reconstruct a `SettlementVoucher` from its JSON contract representation."""
        contract = data["contract"]
        return cls(
            network_id=int(data["network_id"]),
            contract_index=int(contract["index"]),
            contract_subindex=int(contract["subindex"]),
            mandate_id=int(data["mandate_id"]),
            operation=int(data["operation"]),
            cost=int(data["cost"]),
            receipt=bytes(int(b) for b in data["receipt"]),
            evidence=bytes(int(b) for b in data["evidence"]),
            claim_deadline_ms=iso_to_millis(str(data["claim_deadline"])),
        )

    def signing_request(
        self,
        evaluator: str,
        submitter: str,
        *,
        preview_only: bool = False,
        target_contract_version: str = "v2",
    ) -> dict:
        """Unsigned request bundle for external evaluator signing (never reads keys)."""
        return {
            "entrypoint": "settleWithVoucher",
            "status": "awaiting_evaluator_signature",
            "target_contract_version": target_contract_version,
            "preview_only": preview_only,
            "evaluator": evaluator,
            "submitter": submitter,
            "submitted": False,
            "domain": VOUCHER_DOMAIN.decode("ascii"),
            "signing_bytes_hex": self.signing_bytes().hex(),
            "voucher": self.to_contract_json(),
        }
