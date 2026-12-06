"""Journal-backed live submission for module deploy, init, and contract updates.

`deploy_v2.sh` calls this module only when `--execute` is set. Dry runs print
commands and do not enter here. Concordium signs inside `concordium-client`,
which does not return a transaction hash before broadcast. The journal claim
is written first; a crash before the hash is stored stays uncertain and is
not retried.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from app.blockchain.executor import LiveExecutionGuardError, execute_call
from app.blockchain.finality import (
    CorrespondenceError,
    FinalityReceipt,
    IntendedTransaction,
    extract_tx_hash,
    verify_finality,
)
from app.blockchain.indexer import encode_contract_parameter
from app.blockchain.journal import (
    STATUS_FINALIZED_OK,
    STATUS_FINALIZED_REJECTED,
    STATUS_SUBMITTED_UNKNOWN,
    STATUS_SUBMITTING,
    EconomicIntent,
    ExecutionJournal,
    UncertainExecutionError,
)
from app.chain import strip_ansi
from app.deployment import DeploymentConfig, load_deployment
from app.parameters import same_concordium_account

SCHEMA_CONTRACT = "mandate"


def _patient_run(args: list[str]) -> str:
    """Run concordium-client long enough for testnet finality.

    `--no-confirm` still waits until the transaction is finalized. The shared
    helper times out at 60 seconds, which can kill a client after broadcast
    and leave the journal without a transaction hash.
    """
    completed = subprocess.run(
        ["concordium-client", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return strip_ansi(completed.stdout + "\n" + completed.stderr)


def _grpc(ip: str, port: int) -> list[str]:
    if "mainnet" in ip.lower():
        raise LiveExecutionGuardError(f"refusing mainnet endpoint {ip}")
    return ["--grpc-ip", ip, "--grpc-port", str(port), "--secure"]


def _sender_matches(receipt: FinalityReceipt, sender: str) -> bool:
    if receipt.sender is None:
        return False
    return same_concordium_account(receipt.sender, sender) or receipt.sender == sender


def _payload(receipt: FinalityReceipt, *, recovered: bool, extra: dict | None = None) -> dict:
    body = {
        "ok": receipt.ok,
        "recovered": recovered,
        "tx_hash": receipt.tx_hash,
        "block_hash": receipt.block_hash,
        "block_height": receipt.block_height,
        "reject_code": receipt.reject_code,
        "effect": receipt.effect,
        "module_ref": receipt.module_ref,
        "contract_index": receipt.contract_index,
        "contract_subindex": receipt.contract_subindex,
        "entrypoint": receipt.entrypoint,
        "parameter_hex": receipt.parameter_hex,
        "sender": receipt.sender,
        "events": receipt.events,
    }
    if extra:
        body.update(extra)
    return body


def _finish_owned(
    journal: ExecutionJournal,
    intent: EconomicIntent,
    *,
    idempotency_key: str,
    run_id: str,
    step_id: str,
    command: list[str],
    runner,
    verifier,
    check,
) -> dict:
    claim = journal.claim_submission(
        intent,
        idempotency_key=idempotency_key,
        run_id=run_id,
        step_id=step_id,
    )
    if not claim.acquired:
        record = claim.record
        if record.status in (STATUS_FINALIZED_OK, STATUS_FINALIZED_REJECTED) and record.receipt:
            return {**record.receipt, "recovered": True}
        if record.status == STATUS_SUBMITTED_UNKNOWN and record.tx_hash:
            receipt = verifier(record.tx_hash)
            check(receipt)
            payload = _payload(receipt, recovered=True)
            journal.record_finalized(
                idempotency_key,
                ok=receipt.ok,
                tx_hash=receipt.tx_hash,
                block_height=receipt.block_height,
                block_hash=receipt.block_hash,
                reject_code=receipt.reject_code,
                mandate_id=None,
                receipt_dict=payload,
                intent_sha256=intent.digest(),
            )
            return payload
        if record.status == STATUS_SUBMITTING:
            raise UncertainExecutionError(
                f"{idempotency_key} was submitted without a stored transaction hash"
            )
        raise UncertainExecutionError(f"{idempotency_key} is in unexpected status {record.status}")

    assert claim.token is not None
    output = runner(command)
    tx_hash = extract_tx_hash(output)
    if tx_hash is None:
        raise UncertainExecutionError(f"{idempotency_key} did not return a transaction hash")
    journal.record_submitted(idempotency_key, tx_hash, claim_token=claim.token)
    receipt = verifier(tx_hash)
    check(receipt)
    payload = _payload(receipt, recovered=False)
    journal.record_finalized(
        idempotency_key,
        ok=receipt.ok,
        tx_hash=receipt.tx_hash,
        block_height=receipt.block_height,
        block_hash=receipt.block_hash,
        reject_code=receipt.reject_code,
        mandate_id=None,
        receipt_dict=payload,
        intent_sha256=intent.digest(),
    )
    return payload


def deploy_module(
    *,
    journal: ExecutionJournal,
    run_id: str,
    step: str,
    sender: str,
    sender_name: str,
    wasm: Path,
    module_name: str,
    grpc_ip: str,
    grpc_port: int,
    runner=None,
    verifier=None,
) -> dict:
    """Deploy one Wasm artifact. The intent is the artifact hash, not the chain module ref."""
    artifact = sha256(wasm.read_bytes()).hexdigest()
    intent = EconomicIntent(
        network="testnet",
        network_id=2,
        protocol_version="v2",
        module_ref=artifact,
        contract_index=0,
        contract_subindex=0,
        entrypoint="deployModule",
        sender=sender,
        amount_micro_ccd=0,
        parameter_bytes=bytes.fromhex(artifact),
    )

    def check(receipt: FinalityReceipt) -> None:
        if receipt.effect != "module_deployed" or not receipt.ok:
            raise CorrespondenceError(f"module deploy effect was {receipt.effect!r}, ok={receipt.ok}")
        if not receipt.module_ref or len(receipt.module_ref) != 64:
            raise CorrespondenceError("module deploy is missing its on-chain module reference")
        if not _sender_matches(receipt, sender):
            raise CorrespondenceError(f"module deploy sender was {receipt.sender!r}")

    result = _finish_owned(
        journal,
        intent,
        idempotency_key=f"{run_id}:{step}",
        run_id=run_id,
        step_id=step,
        command=[
            *_grpc(grpc_ip, grpc_port),
            "module",
            "deploy",
            str(wasm),
            "--name",
            module_name,
            "--sender",
            sender_name,
            "--no-confirm",
        ],
        runner=runner or _patient_run,
        verifier=verifier or (lambda tx: verify_finality(tx, version="v2")),
        check=check,
    )
    result["artifact_sha256"] = artifact
    return result


def initialize_contract(
    *,
    journal: ExecutionJournal,
    run_id: str,
    step: str,
    sender: str,
    sender_name: str,
    module_ref: str,
    module_name: str,
    contract_name: str,
    schema: Path,
    parameter: object,
    grpc_ip: str,
    grpc_port: int,
    energy: int = 100_000,
    indexer: Path | None = None,
    runner=None,
    verifier=None,
) -> dict:
    """Initialize the module recorded by `deploy_module` and return its contract index."""
    if len(module_ref) != 64:
        raise LiveExecutionGuardError("contract initialization requires the deployed module reference")
    encoded = encode_contract_parameter(
        schema=schema,
        contract_name=SCHEMA_CONTRACT,
        parameter=parameter,
        init=True,
        binary=indexer,
    )
    parameter_path = schema.with_name(f"{step}-parameter.json")
    parameter_path.write_text(json.dumps(parameter, indent=2) + "\n", encoding="utf-8")
    intent = EconomicIntent(
        network="testnet",
        network_id=2,
        protocol_version="v2",
        module_ref=module_ref.lower(),
        contract_index=0,
        contract_subindex=0,
        entrypoint="init",
        sender=sender,
        amount_micro_ccd=0,
        parameter_bytes=bytes.fromhex(encoded),
    )

    def check(receipt: FinalityReceipt) -> None:
        if receipt.effect != "contract_initialized" or receipt.entrypoint != "init" or not receipt.ok:
            raise CorrespondenceError(
                f"init effect was {receipt.effect!r} entrypoint={receipt.entrypoint!r} ok={receipt.ok}"
            )
        if (receipt.module_ref or "").lower() != module_ref.lower():
            raise CorrespondenceError(
                f"init module was {receipt.module_ref}, expected {module_ref}"
            )
        if receipt.contract_index is None or int(receipt.contract_index) <= 0:
            raise CorrespondenceError("init did not return a contract index")
        if (receipt.parameter_hex or "").lower() != encoded:
            raise CorrespondenceError("init parameter bytes do not match the encoded parameter")
        if not _sender_matches(receipt, sender):
            raise CorrespondenceError(f"init sender was {receipt.sender!r}")

    return _finish_owned(
        journal,
        intent,
        idempotency_key=f"{run_id}:{step}",
        run_id=run_id,
        step_id=step,
        command=[
            *_grpc(grpc_ip, grpc_port),
            "contract",
            "init",
            module_name,
            "--contract",
            SCHEMA_CONTRACT,
            "--parameter-json",
            str(parameter_path),
            "--schema",
            str(schema),
            "--energy",
            str(energy),
            "--sender",
            sender_name,
            "--name",
            contract_name,
            "--no-confirm",
        ],
        runner=runner or _patient_run,
        verifier=verifier or (lambda tx: verify_finality(tx, version="v2")),
        check=check,
    )


def update_contract(
    *,
    deployment: DeploymentConfig,
    journal: ExecutionJournal,
    run_id: str,
    step: str,
    entrypoint: str,
    sender: str,
    sender_name: str,
    parameter: object,
    amount_micro: int,
    contract_name: str,
    expect_ok: bool = True,
    expected_reject_code: int | None = None,
    expected_event_kind: str | None = None,
    indexer: Path | None = None,
    energy: int = 100_000,
    grpc_ip: str = "grpc.testnet.concordium.com",
    grpc_port: int = 20000,
    runner=None,
    verifier=None,
) -> dict:
    """Submit one contract update through the mandatory executor."""
    encoded = encode_contract_parameter(
        schema=deployment.schema_path,
        contract_name=SCHEMA_CONTRACT,
        parameter=parameter,
        entrypoint=entrypoint,
        binary=indexer,
    )
    intended = IntendedTransaction(
        contract_index=deployment.contract_index,
        contract_subindex=deployment.contract_subindex,
        entrypoint=entrypoint,
        sender=sender,
        amount_micro_ccd=amount_micro,
        parameter_hex=encoded,
        expect_ok=expect_ok,
        expected_reject_code=expected_reject_code,
        expected_event_kind=expected_event_kind,
        network=deployment.network,
        network_id=deployment.network_id,
        protocol_version=deployment.protocol_version,
        module_ref=deployment.module_ref,
        expected_effect="contract_update" if expect_ok else "rejected",
    )
    call = {
        "entrypoint": entrypoint,
        "protocol_version": deployment.protocol_version,
        "role": sender_name,
        "signer": sender_name,
        "amount": amount_micro,
        "parameter": parameter,
        "authorized": True,
        "reason": "authorized",
        "submitted": False,
    }
    result = execute_call(
        call,
        contract_name=contract_name,
        schema_path=deployment.schema_path,
        execute=True,
        version=deployment.protocol_version,
        energy=energy,
        runner=runner or _patient_run,
        verifier=verifier,
        intended=intended,
        journal=journal,
        run_id=run_id,
        step_id=step,
        deployment=deployment,
        account_address=sender,
        parameter_bytes=bytes.fromhex(encoded),
        grpc_args=_grpc(grpc_ip, grpc_port),
    )
    return {
        "ok": result["onchain_ok"],
        "recovered": result["recovered"],
        "tx_hash": result["tx_hash"],
        "block_hash": result["block_hash"],
        "block_height": result["block_height"],
        "reject_code": result["reject_code"],
        "mandate_id": result.get("mandate_id"),
        "effect": result.get("effect"),
        "module_ref": deployment.module_ref,
        "contract_index": deployment.contract_index,
        "events": result["events"],
        "parameter_hex": encoded,
    }


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Journal-backed MandateGraph testnet execution")
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--run-id", default="deploy-v2")
    parser.add_argument("--step", required=True)
    parser.add_argument("--sender", required=True, help="canonical account address")
    parser.add_argument("--sender-name", required=True, help="concordium-client keyring name")
    parser.add_argument("--grpc-ip", default="grpc.testnet.concordium.com")
    parser.add_argument("--grpc-port", type=int, default=20000)
    parser.add_argument("--out", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)

    deploy = sub.add_parser("module-deploy")
    deploy.add_argument("--wasm", type=Path, required=True)
    deploy.add_argument("--module-name", required=True)

    init = sub.add_parser("contract-init")
    init.add_argument("--module-ref", required=True)
    init.add_argument("--module-name", required=True)
    init.add_argument("--contract-name", required=True)
    init.add_argument("--schema", type=Path, required=True)
    init.add_argument("--parameter-file", type=Path, required=True)
    init.add_argument("--indexer", type=Path)
    init.add_argument("--energy", type=int, default=100_000)

    update = sub.add_parser("contract-update")
    update.add_argument("--deployment", type=Path, required=True)
    update.add_argument("--entrypoint", required=True)
    update.add_argument("--parameter-file", type=Path, required=True)
    update.add_argument("--amount-micro", type=int, default=0)
    update.add_argument("--contract-name", required=True)
    update.add_argument("--indexer", type=Path)
    update.add_argument("--energy", type=int, default=100_000)
    update.add_argument("--expect-ok", choices=("true", "false"), default="true")
    update.add_argument("--expected-reject-code", type=int)
    update.add_argument("--expected-event-kind")

    args = parser.parse_args(argv)
    journal = ExecutionJournal(args.journal)
    if args.command == "module-deploy":
        result = deploy_module(
            journal=journal,
            run_id=args.run_id,
            step=args.step,
            sender=args.sender,
            sender_name=args.sender_name,
            wasm=args.wasm,
            module_name=args.module_name,
            grpc_ip=args.grpc_ip,
            grpc_port=args.grpc_port,
        )
    elif args.command == "contract-init":
        result = initialize_contract(
            journal=journal,
            run_id=args.run_id,
            step=args.step,
            sender=args.sender,
            sender_name=args.sender_name,
            module_ref=args.module_ref,
            module_name=args.module_name,
            contract_name=args.contract_name,
            schema=args.schema,
            parameter=_read_json(args.parameter_file),
            grpc_ip=args.grpc_ip,
            grpc_port=args.grpc_port,
            energy=args.energy,
            indexer=args.indexer,
        )
    else:
        deployment = load_deployment(args.deployment)
        result = update_contract(
            deployment=deployment,
            journal=journal,
            run_id=args.run_id,
            step=args.step,
            entrypoint=args.entrypoint,
            sender=args.sender,
            sender_name=args.sender_name,
            parameter=_read_json(args.parameter_file),
            amount_micro=args.amount_micro,
            contract_name=args.contract_name,
            expect_ok=args.expect_ok == "true",
            expected_reject_code=args.expected_reject_code,
            expected_event_kind=args.expected_event_kind,
            indexer=args.indexer,
            energy=args.energy,
            grpc_ip=args.grpc_ip,
            grpc_port=args.grpc_port,
        )
    text = json.dumps(result)
    print(text)
    if args.out is not None:
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (LiveExecutionGuardError, CorrespondenceError, UncertainExecutionError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
