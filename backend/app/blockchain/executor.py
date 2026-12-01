"""Prepare and (when explicitly opted in) execute Concordium contract calls.

Private keys are NEVER stored in or read by this backend.
- `prepare(calls)` always stops at `awaiting_signature` (`submitted=False`).
- `execute_call(call, ..., execute=False)` defaults to dry-run and returns the exact
  `concordium-client` invocation + JSON parameter without touching the chain.
- When `execute=True` is explicitly passed by an operator with accounts imported in
  their external `concordium-client` keyring, it delegates signing/submission to
  `concordium-client`, independently verifies finality + full transaction
  correspondence via gRPC v2 (`verify_finality` + `verify_correspondence`), and
  records every state transition in an optional durable SQLite `ExecutionJournal`
  so interrupted runs recover safely without duplicate submissions.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile

from app.blockchain.finality import (
    FinalityReceipt,
    IntendedTransaction,
    TransactionPendingError,
    extract_tx_hash,
    verify_correspondence,
    verify_finality,
)
from app.blockchain.journal import (
    STATUS_FINALIZED_OK,
    STATUS_FINALIZED_REJECTED,
    STATUS_SUBMITTED_UNKNOWN,
    STATUS_SUBMITTING,
    ExecutionJournal,
    UncertainExecutionError,
    parameter_digest,
)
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


def _receipt_payload(prepared: dict, receipt: FinalityReceipt, *, recovered: bool = False) -> dict:
    created_id = next(
        (int(ev["id"]) for ev in receipt.events if ev.get("kind") == "created" and "id" in ev),
        None,
    )
    return {
        **prepared,
        "signed": True,
        "submitted": True,
        "awaiting_signature": False,
        "executed": True,
        "recovered": recovered,
        "finalized": receipt.finalized,
        "tx_hash": receipt.tx_hash,
        "block_hash": receipt.block_hash,
        "block_height": receipt.block_height,
        "block_time": receipt.block_time,
        "onchain_ok": receipt.ok,
        "cost_micro_ccd": receipt.cost_micro_ccd,
        "energy": receipt.energy,
        "reject_code": receipt.reject_code,
        "mandate_id": created_id,
        "transfers": receipt.transfers,
        "events": receipt.events,
    }


def _verify_if_intended(receipt: FinalityReceipt, intended: IntendedTransaction | None) -> None:
    if intended is not None:
        verify_correspondence(receipt, intended)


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
    intended: IntendedTransaction | None = None,
    journal: ExecutionJournal | None = None,
    run_id: str = "default",
    step_id: str | None = None,
) -> dict:
    """Dry-run by default; submit through external keyring and verify gRPC finality only if `execute=True`.

    When `journal` and `step_id` are supplied:
    - Already finalized steps are returned immediately without resubmitting (`recovered=True`).
    - Steps interrupted after submission (`SUBMITTED_UNKNOWN`) resolve via `verify_finality(tx_hash)`
      and `verify_correspondence` instead of submitting a duplicate transaction.
    - Steps interrupted mid-submission before capturing a tx_hash (`SUBMITTING`) raise
      `UncertainExecutionError` rather than blindly retrying.
    """
    prepared = signature_request(call)
    if not prepared.get("authorized"):
        return {
            **prepared,
            "executed": False,
            "finalized": False,
            "command": None,
            "receipt": None,
        }

    param_json = json.dumps(prepared["parameter"], indent=2, sort_keys=True) + "\n"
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
    idem_key = f"{run_id}:{step_id}" if (journal is not None and step_id) else None
    param_sha = parameter_digest(param_json)

    # Crash recovery & idempotency check before touching the network.
    if journal is not None and idem_key is not None:
        existing = journal.get(idem_key)
        if existing is not None:
            if existing.parameter_sha256 != param_sha:
                raise UncertainExecutionError(
                    f"idempotency conflict on {idem_key}: parameter digest changed from "
                    f"{existing.parameter_sha256[:12]} to {param_sha[:12]}"
                )
            if existing.status in (STATUS_FINALIZED_OK, STATUS_FINALIZED_REJECTED) and existing.receipt:
                return {**existing.receipt, "recovered": True}
            if existing.status == STATUS_SUBMITTED_UNKNOWN and existing.tx_hash:
                try:
                    receipt = verify_fn(existing.tx_hash)
                except TransactionPendingError as pending:
                    raise UncertainExecutionError(
                        f"step {idem_key} tx {existing.tx_hash} is still pending ({pending}); do not resubmit"
                    ) from pending
                _verify_if_intended(receipt, intended)
                payload = _receipt_payload(prepared, receipt, recovered=True)
                journal.record_finalized(
                    idem_key,
                    ok=receipt.ok,
                    tx_hash=receipt.tx_hash,
                    block_height=receipt.block_height,
                    block_hash=receipt.block_hash,
                    reject_code=receipt.reject_code,
                    mandate_id=payload["mandate_id"],
                    receipt_dict=payload,
                )
                return payload
            if existing.status == STATUS_SUBMITTING:
                raise UncertainExecutionError(
                    f"step {idem_key} crashed during submission before tx_hash was recorded; "
                    f"reconcile chain state manually before retrying"
                )

        journal.begin_submit(
            idempotency_key=idem_key,
            run_id=run_id,
            step_id=step_id or prepared["entrypoint"],
            entrypoint=prepared["entrypoint"],
            sender=prepared["signer"],
            contract_index=intended.contract_index if intended else 0,
            contract_subindex=intended.contract_subindex if intended else 0,
            amount_micro_ccd=int(prepared.get("amount", 0)),
            param_sha256=param_sha,
        )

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
        raise UncertainExecutionError(
            f"transaction hash not found in concordium-client output (outcome uncertain): {output.strip()[:240]}"
        )

    if journal is not None and idem_key is not None:
        journal.record_submitted(idem_key, tx_hash)

    try:
        receipt: FinalityReceipt = verify_fn(tx_hash)
    except TransactionPendingError as pending:
        raise UncertainExecutionError(
            f"submitted tx {tx_hash} is not yet finalized ({pending}); recorded in journal as SUBMITTED_UNKNOWN"
        ) from pending

    _verify_if_intended(receipt, intended)
    payload = _receipt_payload(prepared, receipt, recovered=False)

    if journal is not None and idem_key is not None:
        journal.record_finalized(
            idem_key,
            ok=receipt.ok,
            tx_hash=receipt.tx_hash,
            block_height=receipt.block_height,
            block_hash=receipt.block_hash,
            reject_code=receipt.reject_code,
            mandate_id=payload["mandate_id"],
            receipt_dict=payload,
        )

    return payload
