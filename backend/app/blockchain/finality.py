"""Finality verification and return-value extraction for Concordium transactions.

A simulation return is not a finalized id. `verify_finality()` queries the
Concordium node via `mandate-indexer locate` over raw TLS gRPC v2 to verify
that a submitted transaction is included in a finalized block and decode its
contract events.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from app.blockchain.indexer import DEFAULT_ENDPOINT, _run_json

RETURNED = re.compile(r"Return value:\s*(\d+)")
TX_HASH = re.compile(r"\b([0-9a-fA-F]{64})\b")


@dataclass(frozen=True)
class FinalityReceipt:
    tx_hash: str
    finalized: bool
    block_hash: str
    block_height: int
    ok: bool
    cost_micro_ccd: int
    energy: int
    reject_code: int | None
    events: list[dict]


def returned_id(text: str) -> int | None:
    if "Invocation resulted in success" not in text and 'status "success"' not in text:
        return None
    match = RETURNED.search(text)
    if match is None:
        return None
    return int(match.group(1))


def extract_tx_hash(text: str) -> str | None:
    """Extract a 64-hex Concordium transaction hash from CLI submission output."""
    for line in text.splitlines():
        if "Transaction" in line or "hash" in line.lower():
            match = TX_HASH.search(line)
            if match:
                return match.group(1).lower()
    return None


def verify_finality(
    tx_hash: str,
    *,
    version: str = "v2",
    endpoint: str = DEFAULT_ENDPOINT,
    binary: Path | None = None,
) -> FinalityReceipt:
    """Verify transaction finality directly over raw gRPC v2 via `mandate-indexer locate`."""
    if not TX_HASH.fullmatch(tx_hash.strip()):
        raise ValueError(f"invalid transaction hash: {tx_hash!r}")
    data = _run_json(
        [
            "locate",
            "--tx",
            tx_hash.strip().lower(),
            "--version",
            version,
            "--endpoint",
            endpoint,
        ],
        binary=binary,
        timeout=60,
    )
    return FinalityReceipt(
        tx_hash=data["hash"],
        finalized=True,
        block_hash=data["block_hash"],
        block_height=int(data["block_height"]),
        ok=bool(data["ok"]),
        cost_micro_ccd=int(data["cost_micro_ccd"]),
        energy=int(data["energy"]),
        reject_code=data.get("reject_code"),
        events=list(data.get("events", [])),
    )
