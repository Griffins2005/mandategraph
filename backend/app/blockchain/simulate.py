"""Simulate a contract entrypoint (v1 or v2). This does not submit a transaction."""

import json
import re
import sys
import tempfile
from pathlib import Path

from app.chain import GRPC, SCHEMA, _run, extract_json, finalized_block
from app.deployment import OWNER

ERROR_CODE = re.compile(r"failed with code (-?\d+)")
PHRASES = {
    "AlreadyRegistered": "already registered",
    "AlreadyRevoked": "already revoked",
    "BelowMinimumBudget": "below minimum budget",
    "BudgetExceeded": "budget exceeded",
    "ChildrenLimitExceeded": "too many children",
    "ChildrenOutstanding": "children outstanding",
    "ContractSender": "contract sender",
    "DelegationDisabled": "delegation disabled",
    "DepthExceeded": "depth exceeded",
    "DuplicateReceipt": "duplicate receipt",
    "EvaluatorRequired": "evaluator required",
    "ExpirationEscalation": "expiration escalation",
    "Inactive": "inactive",
    "InvalidAmount": "amount must be positive",
    "InvalidClaimGrace": "claim grace exceeded",
    "InvalidExpiration": "invalid expiration",
    "InvalidReceipt": "invalid receipt",
    "InvalidScope": "invalid scope",
    "InvalidSignature": "invalid voucher signature",
    "InvalidVoucher": "invalid voucher",
    "LogFailed": "log rejected",
    "NotClosable": "not closable",
    "Overflow": "overflow",
    "OwnerRequired": "owner required",
    "Parse": "parameter rejected",
    "ScopeEscalation": "scope escalation",
    "TransferFailed": "transfer failed",
    "Unauthorized": "unauthorized",
    "UnknownAgent": "unknown agent",
    "UnknownMandate": "unknown mandate",
    "VoucherExpired": "voucher expired",
}


def ccd_amount(micro: int) -> str:
    sign = "-" if micro < 0 else ""
    value = abs(int(micro))
    return f"{sign}{value // 1_000_000}.{value % 1_000_000:06d}"


def _option_account(value: str | dict | None) -> dict | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    return {"Some": [value]}


def invocation(path: str, body: dict, *, version: str = "v1") -> tuple[str, str, str]:
    if path == "/register":
        return "registerAgent", json.dumps(body["agent"]) + "\n", "0.000000"
    if path == "/roots":
        parameter: dict = {
            "holder": body["holder"],
            "scope": body["scope"],
            "expires": body["expires"],
            "delegable": body.get("delegable", True),
        }
        if version == "v2":
            parameter["evaluator"] = _option_account(body.get("evaluator"))
            parameter["claim_grace_ms"] = int(body.get("claim_grace_ms", 0))
        return "createRoot", json.dumps(parameter) + "\n", ccd_amount(body["budget"])
    if path == "/delegations":
        parameter = {
            "parent": body["parent"],
            "holder": body["holder"],
            "scope": body["scope"],
            "budget": body["budget"],
            "expires": body["expires"],
            "delegable": body.get("delegable", False),
        }
        if version == "v2":
            parameter["evaluator"] = _option_account(body.get("evaluator"))
            parameter["claim_grace_ms"] = int(body.get("claim_grace_ms", 0))
        return "delegate", json.dumps(parameter) + "\n", "0.000000"
    if path == "/settlements":
        evidence = body.get("evidence") or [1, *([0] * 31)]
        parameter = {
            "id": body["mandate_id"],
            "operation": body["operation"],
            "cost": body["cost"],
            "receipt": body["receipt"],
            "evidence": evidence,
        }
        return "settle", json.dumps(parameter) + "\n", "0.000000"
    if path == "/vouchers":
        if version != "v2":
            raise ValueError("settleWithVoucher simulation requires a v2 contract")
        parameter = {
            "voucher": body["voucher"],
            "signatures": body["signatures"],
        }
        return "settleWithVoucher", json.dumps(parameter) + "\n", "0.000000"
    if path == "/revocations":
        return "revoke", f"{body['mandate_id']}\n", "0.000000"
    if path == "/closures":
        return "close", f"{body['mandate_id']}\n", "0.000000"
    raise ValueError(f"unsupported preview {path}")


def error_name(text: str) -> str | None:
    marker = text.find("Error value:")
    if marker < 0:
        return None
    parsed = extract_json(text[marker:])
    if not isinstance(parsed, dict) or len(parsed) != 1:
        return None
    return next(iter(parsed))


def parse_invocation(text: str) -> dict:
    if "Could not decode parameters" in text:
        reason = "invalid account" if "Base 58" in text or "checksum" in text else "parameter rejected"
        return {"allowed": False, "reason": reason, "reached_node": False}
    if "Invocation resulted in success" in text:
        return {"allowed": True, "reason": "simulation accepted"}
    if "Invocation resulted in failure" in text:
        name = error_name(text)
        phrase = PHRASES.get(name, name or "rejected")
        code = ERROR_CODE.search(text)
        if code is not None:
            phrase = f"{phrase} · code {code.group(1)}"
        return {"allowed": False, "reason": phrase}
    return {"allowed": False, "reason": "simulation did not return a result"}


def _finalized(run) -> str:
    error: Exception | None = None
    for _ in range(2):
        try:
            return finalized_block(run([*GRPC, "consensus", "status"]))
        except ValueError as failed:
            error = failed
    raise error or ValueError("last finalized block was not in the client output")


def simulate_request(
    path: str,
    body: dict,
    run=_run,
    *,
    version: str = "v1",
    contract_name: str = "mandategraph",
    schema_path: Path | None = None,
) -> dict:
    schema = schema_path or SCHEMA
    if not schema.is_file():
        raise FileNotFoundError(f"Missing schema at {schema}")
    entrypoint, parameter, amount = invocation(path, body, version=version)
    block = _finalized(run)
    with tempfile.TemporaryDirectory(prefix="mandategraph-") as directory:
        parameter_path = Path(directory) / "parameter.json"
        parameter_path.write_text(parameter)
        text = run(
            [
                *GRPC,
                "contract",
                "invoke",
                contract_name,
                "--entrypoint",
                entrypoint,
                "--parameter-json",
                str(parameter_path),
                "--schema",
                str(schema),
                "--amount",
                amount,
                "--energy",
                "10000",
                "--invoker-account",
                body.get("sender") or OWNER,
                "--block",
                block,
            ]
        )
    result = parse_invocation(text)
    result.update(final=False, simulated=True, cached=False, version=version)
    if result.get("reached_node", True):
        result["block"] = block
    return result


def main() -> None:
    from app.deployment import load_deployment

    request = json.loads(sys.argv[1])
    cfg = load_deployment()
    try:
        body = simulate_request(
            request["path"],
            request.get("body") or {},
            version=request.get("version", cfg.protocol_version),
            contract_name=request.get("contract_name", cfg.contract_name),
            schema_path=Path(request["schema"]) if request.get("schema") else cfg.schema_path,
        )
        status = 200
    except (ValueError, OSError, TimeoutError) as error:
        body = {"allowed": False, "reason": str(error), "final": False, "simulated": True}
        status = 200
    json.dump({"status": status, "body": body}, sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
