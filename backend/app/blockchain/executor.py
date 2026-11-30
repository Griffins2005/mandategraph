"""Prepare and (when explicitly opted in) execute Concordium contract calls.

Private keys are NEVER stored in or read by this backend.
- `prepare(calls)` always stops at `awaiting_signature` (`submitted=False`).
- `execute_call(call, ..., execute=False)` defaults to dry-run and returns the exact
  `concordium-client` invocation + JSON parameter without touching the chain.
- When `execute=True` is explicitly passed by an operator with accounts imported in
  their external `concordium-client` keyring, it delegates signing/submission to
  `concordium-client` and independently verifies finality via gRPC v2 (`verify_finality`).
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

from app.blockchain.finality import FinalityReceipt, extract_tx_hash, verify_finality
from app.blockchain.signer import signature_request
from app.blockchain.simulate import ccd_amount
from app.chain import GRPC, _run


def prepare(calls: list[dict]) -> list[dict]:
    return [signature_request(call) for call in calls]


def build_cli_command(
    call: dict,
    *,
    contract_name: str,
    schema_path: Path,
    parameter_path: Path,
    energy: int = 100_000,
    grpc_args: list[str] | None = None,
) -> list[str]:
    """Build the exact external `concordium-client contract update` command for one call."""
    entrypoint = call["entrypoint"]
    sender = call["signer"]
    amount_micro = int(call.get("amount", 0))
    args = [
        *(grpc_args if grpc_args is not None else GRPC),
        "contract",
        "update",
        contract_name,
        "--entrypoint",
        entrypoint,
        "--parameter-json",
        str(parameter_path),
        "--schema",
        str(schema_path),
        "--energy",
        str(energy),
        "--sender",
        sender,
        "--no-confirm",
    ]
    if amount_micro > 0:
        args.extend(["--amount", ccd_amount(amount_micro)])
    return args


def execute_call(
    call: dict,
    *,
    contract_name: str,
    schema_path: Path,
    execute: bool = False,
    version: str = "v2",
    energy: int = 100_000,
    runner=None,
    verifier=None,
) -> dict:
    """Dry-run by default; submit through external keyring and verify gRPC finality only if `execute=True`."""
    prepared = signature_request(call)
    if not prepared.get("authorized"):
        return {
            **prepared,
            "executed": False,
            "finalized": False,
            "command": None,
            "receipt": None,
        }

    param_json = json.dumps(prepared["parameter"], indent=2) + "\n"
    if not execute:
        cmd = build_cli_command(
            prepared,
            contract_name=contract_name,
            schema_path=schema_path,
            parameter_path=Path("<parameter.json>"),
            energy=energy,
        )
        return {
            **prepared,
            "executed": False,
            "finalized": False,
            "dry_run": True,
            "command": ["concordium-client", *cmd],
            "parameter_json": param_json,
            "receipt": None,
        }

    if not schema_path.is_file():
        raise FileNotFoundError(f"Missing schema at {schema_path}")

    run_fn = runner or _run
    verify_fn = verifier or (lambda tx: verify_finality(tx, version=version))

    with tempfile.TemporaryDirectory(prefix="mandategraph-exec-") as directory:
        param_path = Path(directory) / "parameter.json"
        param_path.write_text(param_json)
        cmd = build_cli_command(
            prepared,
            contract_name=contract_name,
            schema_path=schema_path,
            parameter_path=param_path,
            energy=energy,
        )
        output = run_fn(cmd)

    tx_hash = extract_tx_hash(output)
    if tx_hash is None:
        raise RuntimeError(f"transaction hash not found in concordium-client output: {output.strip()[:240]}")

    receipt: FinalityReceipt = verify_fn(tx_hash)
    return {
        **prepared,
        "signed": True,
        "submitted": True,
        "awaiting_signature": False,
        "executed": True,
        "finalized": receipt.finalized,
        "tx_hash": receipt.tx_hash,
        "block_hash": receipt.block_hash,
        "block_height": receipt.block_height,
        "onchain_ok": receipt.ok,
        "reject_code": receipt.reject_code,
        "events": receipt.events,
    }
