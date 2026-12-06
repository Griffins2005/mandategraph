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
        snapshot_block: str | None = None,
    ) -> dict:
        """Unsigned request bundle for external evaluator signing (never reads keys)."""
        executable = (not preview_only) and bool(snapshot_block) and target_contract_version == "v2"
        return {
            "entrypoint": "settleWithVoucher",
            "status": "awaiting_evaluator_signature",
            "target_contract_version": target_contract_version,
            "preview_only": preview_only,
            "executable": executable,
            "mandate_id_source": "finalized_onchain_state" if executable else "simulated_fixture",
            "snapshot_block": snapshot_block,
            "evaluator": evaluator,
            "submitter": submitter,
            "submitted": False,
            "domain": VOUCHER_DOMAIN.decode("ascii"),
            "signing_bytes_hex": self.signing_bytes().hex(),
            "voucher": self.to_contract_json(),
        }


def assert_executable_voucher(request: dict) -> SettlementVoucher:
    """Reject any simulated/preview/non-v2 voucher before signing or submission."""
    if request.get("preview_only") is not False:
        raise ValueError("refusing to sign or execute a preview/simulated voucher")
    if request.get("executable") is not True:
        raise ValueError("voucher request is not marked executable from finalized v2 state")
    if request.get("mandate_id_source") != "finalized_onchain_state":
        raise ValueError(f"untrusted mandate_id_source: {request.get('mandate_id_source')!r}")
    if request.get("target_contract_version") != "v2":
        raise ValueError(
            f"vouchers require target_contract_version='v2', got {request.get('target_contract_version')!r}"
        )
    block = str(request.get("snapshot_block") or "")
    if len(block) != 64 or any(c not in "0123456789abcdefABCDEF" for c in block):
        raise ValueError("executable voucher must carry a 64-hex finalized snapshot_block")
    voucher = SettlementVoucher.from_contract_json(request["voucher"])
    if voucher.signing_bytes().hex() != request.get("signing_bytes_hex"):
        raise ValueError("voucher JSON does not match signing_bytes_hex")
    return voucher


def validate_account_signatures(signatures: dict) -> dict:
    """Validate Concordium `AccountSignatures` JSON schema: `{cred_idx: {key_idx: 128-hex}}`."""
    if not isinstance(signatures, dict) or not signatures:
        raise ValueError("signatures must be a non-empty object mapping credential indices to key signatures")
    normalized: dict[str, dict[str, str]] = {}
    for cred_idx, cred_sigs in signatures.items():
        if not str(cred_idx).isdigit() or not (0 <= int(cred_idx) <= 255):
            raise ValueError(f"invalid credential index: {cred_idx!r}")
        if not isinstance(cred_sigs, dict) or not cred_sigs:
            raise ValueError(f"credential {cred_idx} must contain at least one key signature")
        norm_keys: dict[str, str] = {}
        for key_idx, sig_hex in cred_sigs.items():
            if not str(key_idx).isdigit() or not (0 <= int(key_idx) <= 255):
                raise ValueError(f"invalid key index: {key_idx!r}")
            if not isinstance(sig_hex, str) or len(sig_hex) != 128:
                raise ValueError(
                    f"Ed25519 signature for ({cred_idx},{key_idx}) must be 64 bytes (128 hex chars)"
                )
            bytes.fromhex(sig_hex)
            norm_keys[str(int(key_idx))] = sig_hex.lower()
        normalized[str(int(cred_idx))] = norm_keys
    return normalized


def format_voucher_update_param(request: dict, signatures: dict) -> dict:
    """Build the schema JSON for `mandate.settleWithVoucher`.

    Concordium serializes `AccountSignatures` as a map of maps, and each
    signature as the `Ed25519` enum whose single field is a hex string.
    """
    voucher = assert_executable_voucher(request)
    normalized = validate_account_signatures(signatures)
    encoded = [
        [
            int(cred_idx),
            [[int(key_idx), {"Ed25519": [sig_hex]}] for key_idx, sig_hex in keys.items()],
        ]
        for cred_idx, keys in normalized.items()
    ]
    return {
        "voucher": voucher.to_contract_json(),
        "signatures": encoded,
    }
