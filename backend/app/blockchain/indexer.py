"""Bridge to the Rust Concordium gRPC v2 event indexer (`indexer/`).

Reads pinned finalized contract snapshots and verified block-range event replays
directly from `mandate-indexer` JSON output — avoiding `concordium-client` CLI
stdout scraping whenever the binary is built.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
INDEXER_DIR = REPO / "indexer"
DEFAULT_ENDPOINT = "https://grpc.testnet.concordium.com:20000"


def find_binary() -> Path | None:
    override = os.environ.get("MANDATE_INDEXER_BIN")
    if override:
        path = Path(override)
        return path if path.is_file() else None
    for profile in ("release", "debug"):
        candidate = INDEXER_DIR / "target" / profile / "mandate-indexer"
        if candidate.is_file():
            return candidate
    return None


def _run_json(args: list[str], binary: Path | None = None, timeout: int = 120) -> dict:
    exe = binary or find_binary()
    if exe is None:
        raise FileNotFoundError("mandate-indexer binary not built (run `cargo build` in indexer/)")
    completed = subprocess.run(
        [str(exe), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(f"mandate-indexer failed ({completed.returncode}): {detail}")
    return json.loads(completed.stdout)


def normalize_mandate(raw: dict) -> dict:
    budget = int(raw["budget"])
    spent = int(raw["spent"])
    refunded = int(raw.get("refunded", "0"))
    allocated = int(raw["allocated"])
    available = int(raw.get("available", str(budget - spent - refunded - allocated)))
    out = {
        "id": int(raw["id"]),
        "parent": None if raw.get("parent") is None else int(raw["parent"]),
        "issuer": raw["issuer"],
        "holder": raw["holder"],
        "scope": int(raw["scope"]),
        "budget": budget,
        "spent": spent,
        "refunded": refunded,
        "allocated": allocated,
        "available": available,
        "expires": raw["expires"],
        "delegable": bool(raw["delegable"]),
        "revoked": bool(raw["revoked"]),
        "closed": bool(raw["closed"]),
    }
    for optional in ("evaluator", "active_children", "open_descendants", "claim_grace_ms", "revoked_at"):
        if optional in raw and raw[optional] is not None:
            out[optional] = raw[optional]
    return out


def fetch_snapshot(
    contract_index: int = 13175,
    subindex: int = 0,
    endpoint: str = DEFAULT_ENDPOINT,
    binary: Path | None = None,
) -> dict:
    """Read a finalized contract snapshot via raw gRPC v2."""
    raw = _run_json(
        [
            "snapshot",
            "--contract",
            str(contract_index),
            "--subindex",
            str(subindex),
            "--endpoint",
            endpoint,
        ],
        binary=binary,
        timeout=60,
    )
    return {
        "version": raw.get("version", "v1"),
        "module": raw.get("module", ""),
        "contract": raw.get("contract", {"index": contract_index, "subindex": subindex}),
        "block": raw["block"],
        "balance": int(raw["balance"]),
        "mandates": [normalize_mandate(m) for m in raw.get("mandates", [])],
        "totals": raw.get("totals"),
        "source": "grpc-v2-indexer",
    }


def fetch_replay(
    contract_index: int,
    from_height: int,
    to_height: int,
    subindex: int = 0,
    endpoint: str = DEFAULT_ENDPOINT,
    concurrency: int = 3,
    binary: Path | None = None,
) -> dict:
    """Stream finalized blocks via gRPC v2 and reconcile event fold against on-chain state."""
    return _run_json(
        [
            "replay",
            "--contract",
            str(contract_index),
            "--subindex",
            str(subindex),
            "--from-height",
            str(from_height),
            "--to-height",
            str(to_height),
            "--concurrency",
            str(concurrency),
            "--endpoint",
            endpoint,
        ],
        binary=binary,
        timeout=300,
    )
