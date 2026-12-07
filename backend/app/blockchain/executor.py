"""Prepare and, only when explicitly opted in, execute Concordium contract calls.

Private keys are never stored or read here.
- `prepare(calls)` always stops at `awaiting_signature`.
- `execute_call(..., execute=False)` is a dry run. It returns the command and
  does not touch the journal or the chain.
- `execute_call(..., execute=True)` fails closed unless the caller supplies a
  verified deployment, a complete intended transaction, and a durable journal.
  Submission ownership is claimed atomically. A crash after the claim and
  before a stored transaction hash stays `SUBMITTING` and must not be retried.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import tempfile

from app.blockchain.finality import (
    CorrespondenceError,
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
    EconomicIntent,
    ExecutionJournal,
    UncertainExecutionError,
    canonical_parameter_bytes,
)
from app.blockchain.signer import signature_request
from app.blockchain.simulate import ccd_amount
from app.chain import GRPC, _run
from app.deployment import DeploymentConfig
from app.parameters import canonical_account_id, same_concordium_account


class LiveExecutionGuardError(RuntimeError):
    """Live execution refused because a mandatory safety input is missing or inconsistent."""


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
        "effect": receipt.effect,
        "module_ref": receipt.module_ref,
        "parameter_hex": receipt.parameter_hex,
    }


def _same_sender(left: str, right: str) -> bool:
    if canonical_account_id(left) is not None and canonical_account_id(right) is not None:
        return same_concordium_account(left, right)
    return left == right


def _guard_live_execution(
    prepared: dict,
    *,
    schema_path: Path,
    intended: IntendedTransaction | None,
    journal: ExecutionJournal | None,
    step_id: str | None,
    deployment: DeploymentConfig | None,
    account_address: str | None,
    parameter_bytes: bytes | None,
) -> tuple[DeploymentConfig, IntendedTransaction, ExecutionJournal, str, str, bytes]:
    if journal is None or not step_id:
        raise LiveExecutionGuardError("live execution requires a durable ExecutionJournal and step_id")
    if intended is None:
        raise LiveExecutionGuardError("live execution requires a complete IntendedTransaction")
    if deployment is None:
        raise LiveExecutionGuardError("live execution requires a verified DeploymentConfig")
    if deployment.network == "mainnet" or deployment.network_id == 1 or intended.network_id == 1:
        raise LiveExecutionGuardError("refusing to execute on mainnet")
    if deployment.network != intended.network or deployment.network_id != intended.network_id:
        raise LiveExecutionGuardError("intended transaction network does not match the deployment")
    if deployment.protocol_version != intended.protocol_version:
        raise LiveExecutionGuardError("intended protocol version does not match the deployment")
    if (
        deployment.contract_index != intended.contract_index
        or deployment.contract_subindex != intended.contract_subindex
    ):
        raise LiveExecutionGuardError("intended contract address does not match the deployment")
    if len(deployment.module_ref) != 64 or intended.module_ref.lower() != deployment.module_ref.lower():
        raise LiveExecutionGuardError("live execution requires the deployed module reference")
    if deployment.protocol_version == "v2" and len(deployment.deployment_block_hash) != 64:
        raise LiveExecutionGuardError("v2 deployment is missing its finalized deployment block hash")
    if schema_path.resolve() != deployment.schema_path.resolve():
        raise LiveExecutionGuardError("schema path does not match the deployment manifest")
    if prepared["entrypoint"] != intended.entrypoint:
        raise LiveExecutionGuardError(
            f"call entrypoint {prepared['entrypoint']!r} does not match intended {intended.entrypoint!r}"
        )
    if int(prepared.get("amount", 0)) != intended.amount_micro_ccd:
        raise LiveExecutionGuardError("attached microCCD amount does not match the intended transaction")
    identity = account_address or str(prepared["signer"])
    if not _same_sender(identity, intended.sender):
        raise LiveExecutionGuardError("sender does not match the intended canonical account")
    submitted = parameter_bytes if parameter_bytes is not None else canonical_parameter_bytes(prepared["parameter"])
    if intended.parameter_hex is not None:
        try:
            expected = bytes.fromhex(intended.parameter_hex)
        except ValueError as exc:
            raise LiveExecutionGuardError("intended parameter_hex is not hexadecimal") from exc
        if submitted != expected:
            raise LiveExecutionGuardError("parameter bytes do not match the intended chain parameter")
    return deployment, intended, journal, step_id, identity, submitted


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
    deployment: DeploymentConfig | None = None,
    account_address: str | None = None,
    parameter_bytes: bytes | None = None,
    grpc_args: list[str] | None = None,
    after_accepted: Callable[[str], None] | None = None,
    registry_allowlist: set[str] | frozenset[str] | None = None,
    registry_transport=None,
) -> dict:
    """Dry-run by default. Live execution claims the journal row before broadcast.

    `concordium-client contract update` signs and broadcasts in one process.
    This executor persists `SUBMITTING` before that process starts. If the
    process is interrupted before the transaction hash is stored, the journal
    stays `SUBMITTING` and a restart reports uncertainty instead of signing a
    second transaction. The CLI does not return a transaction hash before
    broadcast, so a crash in that window cannot be resolved from the journal
    alone.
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
            grpc_args=grpc_args,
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

    deployment, intended, journal, step_id, identity, submitted = _guard_live_execution(
        prepared,
        schema_path=schema_path,
        intended=intended,
        journal=journal,
        step_id=step_id,
        deployment=deployment,
        account_address=account_address,
        parameter_bytes=parameter_bytes,
    )
    intent = EconomicIntent(
        network=deployment.network,
        network_id=deployment.network_id,
        protocol_version=deployment.protocol_version,
        module_ref=deployment.module_ref,
        contract_index=deployment.contract_index,
        contract_subindex=deployment.contract_subindex,
        entrypoint=intended.entrypoint,
        sender=identity,
        amount_micro_ccd=intended.amount_micro_ccd,
        parameter_bytes=submitted,
    )
    identity_record = _delegation_identity(
        intended.entrypoint,
        prepared.get("parameter"),
        registry_allowlist,
        registry_transport,
    )
    idem_key = f"{run_id}:{step_id}"
    claim = journal.claim_submission(
        intent,
        idempotency_key=idem_key,
        run_id=run_id,
        step_id=step_id,
    )
    if not claim.acquired:
        return _recover_existing(
            claim.record,
            prepared,
            intended,
            journal,
            idem_key,
            intent.digest(),
            verifier or (lambda tx: verify_finality(tx, version=version)),
        )

    assert claim.token is not None
    if identity_record is not None:
        journal.attach_identity(
            idem_key,
            {**identity_record, "intent_sha256": intent.digest()},
            claim_token=claim.token,
        )
    run_fn = runner or _run
    verify_fn = verifier or (lambda tx: verify_finality(tx, version=version))
    try:
        with tempfile.TemporaryDirectory(prefix="mandategraph-exec-") as directory:
            param_path = Path(directory) / "parameter.json"
            param_path.write_text(param_json)
            cmd = build_cli_command(
                prepared,
                contract_name=contract_name,
                schema_path=schema_path,
                parameter_path=param_path,
                energy=energy,
                grpc_args=grpc_args,
            )
            output = run_fn(cmd)
    except Exception:
        # The external client may have broadcast before this process observed
        # the failure. Leave the claim in SUBMITTING.
        raise

    tx_hash = extract_tx_hash(output)
    if tx_hash is None:
        raise UncertainExecutionError(
            f"transaction hash not found in concordium-client output (outcome uncertain): {output.strip()[:240]}"
        )
    if after_accepted is not None:
        after_accepted(tx_hash)
    journal.record_submitted(idem_key, tx_hash, claim_token=claim.token)
    return _verify_and_finalize(
        tx_hash,
        prepared,
        intended,
        journal,
        idem_key,
        intent.digest(),
        verify_fn,
        recovered=False,
    )


def _delegation_identity(entrypoint: str, parameter: object, allowlist, transport) -> dict | None:
    """Refuse a new mandate holder before the journal claims submission.

    The check applies only when `MANDATEGRAPH_REQUIRE_REGISTRY` is set. Direct
    contract callers are outside this path. A refusal raises before
    `claim_submission`, so a rejected identity does not leave a SUBMITTING row.
    """
    if entrypoint not in {"delegate", "createRoot"}:
        return None
    from app.identity.registry import live_delegation_decision

    if not isinstance(parameter, dict) or not parameter.get("holder"):
        decision = live_delegation_decision("", allowlist or set(), transport=transport)
        if decision["required"]:
            raise LiveExecutionGuardError("delegation parameter is missing the holder account")
        return None
    decision = live_delegation_decision(str(parameter["holder"]), allowlist or set(), transport=transport)
    if decision["required"] and not decision["allowed"]:
        raise LiveExecutionGuardError(str(decision["reason"]))
    if not decision["required"]:
        return None
    return decision


def _recover_existing(record, prepared, intended, journal, idem_key, intent_sha256, verify_fn) -> dict:
    if record.status in (STATUS_FINALIZED_OK, STATUS_FINALIZED_REJECTED):
        if not record.receipt:
            raise UncertainExecutionError(f"step {idem_key} is finalized without a stored receipt")
        return {**record.receipt, "recovered": True}
    if record.status == STATUS_SUBMITTED_UNKNOWN and record.tx_hash:
        try:
            receipt = verify_fn(record.tx_hash)
        except TransactionPendingError as pending:
            raise UncertainExecutionError(
                f"step {idem_key} tx {record.tx_hash} is still pending ({pending}); do not resubmit"
            ) from pending
        return _verify_and_finalize(
            record.tx_hash,
            prepared,
            intended,
            journal,
            idem_key,
            intent_sha256,
            lambda _tx: receipt,
            recovered=True,
        )
    if record.status == STATUS_SUBMITTING:
        raise UncertainExecutionError(
            f"step {idem_key} is owned for submission but has no transaction hash; "
            "reconcile the account sequence before retrying"
        )
    raise UncertainExecutionError(f"step {idem_key} is in unexpected status {record.status}")


def _verify_and_finalize(
    tx_hash: str,
    prepared: dict,
    intended: IntendedTransaction,
    journal: ExecutionJournal,
    idem_key: str,
    intent_sha256: str,
    verify_fn,
    *,
    recovered: bool,
) -> dict:
    try:
        receipt: FinalityReceipt = verify_fn(tx_hash)
    except TransactionPendingError as pending:
        raise UncertainExecutionError(
            f"submitted tx {tx_hash} is not yet finalized ({pending}); journal status remains SUBMITTED_UNKNOWN"
        ) from pending
    try:
        verify_correspondence(receipt, intended)
    except CorrespondenceError:
        # The hash is durable. Do not overwrite it with a success receipt and
        # do not broadcast a replacement.
        raise
    payload = _receipt_payload(prepared, receipt, recovered=recovered)
    journal.record_finalized(
        idem_key,
        ok=receipt.ok,
        tx_hash=receipt.tx_hash,
        block_height=receipt.block_height,
        block_hash=receipt.block_hash,
        reject_code=receipt.reject_code,
        mandate_id=payload["mandate_id"],
        receipt_dict=payload,
        intent_sha256=intent_sha256,
    )
    return payload
