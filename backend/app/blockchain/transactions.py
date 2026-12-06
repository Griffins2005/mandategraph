"""Contract calls for one research workflow.

Each call is the parameter a role would sign. Nothing here is submitted.
Defaults to the v2 contract parameter schema (`evaluator`, `claim_grace_ms`);
pass `protocol_version="v1"` only when targeting legacy v1 instances (<13175,0>).
"""

from datetime import datetime
import os

from app.agents.research import plan
from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH
from app.blockchain.vouchers import NETWORK_TESTNET, SettlementVoucher, iso_to_millis
from app.evidence.artifacts import digest
from app.evidence.verification import matches
from app.parameters import parse_time
from app.preview import preview_delegate, preview_register, preview_root, preview_settlement

MICRO = 1_000_000
SCOPE = {"read": 1, "analyze": 2}
DEFAULT_CLAIM_GRACE_MS = 60_000


def as_bytes(hex_hash: str) -> list[int]:
    raw = bytes.fromhex(hex_hash)
    if len(raw) != 32:
        raise ValueError("hash must be 32 bytes")
    return list(raw)


def _call(
    entrypoint: str,
    role: str,
    signer: str,
    parameter: dict | str,
    amount: int,
    decision: tuple[bool, str],
    protocol_version: str = "v2",
) -> dict:
    allowed, reason = decision
    return {
        "entrypoint": entrypoint,
        "protocol_version": protocol_version,
        "role": role,
        "signer": signer,
        "amount": amount,
        "parameter": parameter,
        "authorized": allowed,
        "reason": reason,
        "submitted": False,
    }


def _mandate(
    mandate_id: int,
    parent: int | None,
    issuer: str,
    holder: str,
    scope: int,
    budget: int,
    expires: str,
    delegable: bool,
) -> dict:
    return {
        "id": mandate_id,
        "parent": parent,
        "issuer": issuer,
        "holder": holder,
        "scope": scope,
        "budget": budget,
        "spent": 0,
        "allocated": 0,
        "available": budget,
        "expires": expires,
        "delegable": delegable,
        "revoked": False,
        "closed": False,
    }


def _root_param(
    holder: str,
    scope: int,
    expires: str,
    delegable: bool,
    *,
    protocol_version: str,
    evaluator: str | None = None,
    claim_grace_ms: int = DEFAULT_CLAIM_GRACE_MS,
) -> dict:
    param: dict = {
        "holder": holder,
        "scope": scope,
        "expires": expires,
        "delegable": delegable,
    }
    if protocol_version == "v2":
        param["evaluator"] = None if evaluator is None else {"Some": [evaluator]}
        param["claim_grace_ms"] = claim_grace_ms
    return param


def _delegate_param(
    parent: int,
    holder: str,
    scope: int,
    budget: int,
    expires: str,
    delegable: bool,
    *,
    protocol_version: str,
    evaluator: str | None = None,
    claim_grace_ms: int = DEFAULT_CLAIM_GRACE_MS,
) -> dict:
    param: dict = {
        "parent": parent,
        "holder": holder,
        "scope": scope,
        "budget": budget,
        "expires": expires,
        "delegable": delegable,
    }
    if protocol_version == "v2":
        param["evaluator"] = None if evaluator is None else {"Some": [evaluator]}
        param["claim_grace_ms"] = claim_grace_ms
    return param


def signable_plan(
    report: dict,
    expires: str,
    now: datetime,
    accounts: dict[str, str] | None = None,
    *,
    protocol_version: str = "v2",
    claim_grace_ms: int = DEFAULT_CLAIM_GRACE_MS,
) -> list[dict]:
    if protocol_version not in ("v1", "v2"):
        raise ValueError(f"unsupported protocol_version: {protocol_version!r}")
    bound = accounts or {}

    def account(role: str) -> str:
        return bound.get(role, role)

    owner = account(OWNER)
    research = account(RESEARCH)
    evaluator = account(EVALUATOR)
    agents: set[str] = set()
    mandates: list[dict] = []
    receipts: set[tuple[int, ...]] = set()
    calls = []

    for role in (RESEARCH, DATA, ANALYST):
        holder = account(role)
        decision = preview_register(owner, holder, owner, agents)
        calls.append(_call("registerAgent", OWNER, owner, holder, 0, decision, protocol_version))
        if decision[0]:
            agents.add(holder)

    root_scope = SCOPE["read"] | SCOPE["analyze"]
    decision = preview_root(owner, research, root_scope, 100 * MICRO, expires, owner, agents, now)
    calls.append(
        _call(
            "createRoot",
            OWNER,
            owner,
            _root_param(
                research,
                root_scope,
                expires,
                True,
                protocol_version=protocol_version,
                evaluator=None,
                claim_grace_ms=claim_grace_ms,
            ),
            100 * MICRO,
            decision,
            protocol_version,
        )
    )
    if decision[0]:
        mandates.append(_mandate(1, None, owner, research, root_scope, 100 * MICRO, expires, True))

    jobs = plan()
    next_id = 2
    for job in jobs:
        holder = account(job["holder"])
        scope = SCOPE[job["scope"][0]]
        decision = preview_delegate(research, 1, holder, scope, job["budget"], expires, mandates, agents, now)
        calls.append(
            _call(
                "delegate",
                RESEARCH,
                research,
                _delegate_param(
                    1,
                    holder,
                    scope,
                    job["budget"],
                    expires,
                    False,
                    protocol_version=protocol_version,
                    evaluator=None,
                    claim_grace_ms=claim_grace_ms,
                ),
                0,
                decision,
                protocol_version,
            )
        )
        if decision[0]:
            parent = mandates[0]
            parent["allocated"] += job["budget"]
            parent["available"] -= job["budget"]
            mandates.append(_mandate(next_id, 1, research, holder, scope, job["budget"], expires, False))
            next_id += 1

    extra = preview_delegate(research, 1, account(DATA), SCOPE["read"], 50 * MICRO, expires, mandates, agents, now)
    calls.append(
        _call(
            "delegate",
            RESEARCH,
            research,
            _delegate_param(
                1,
                account(DATA),
                SCOPE["read"],
                50 * MICRO,
                expires,
                False,
                protocol_version=protocol_version,
                evaluator=None,
                claim_grace_ms=claim_grace_ms,
            ),
            0,
            extra,
            protocol_version,
        )
    )

    artifacts = {item["role"]: item for item in report["artifacts"]}
    for index, job in enumerate(jobs):
        artifact = artifacts[job["holder"]]
        evidence = as_bytes(artifact["hash"])
        receipt = tuple(as_bytes(digest(f"{job['name']}:{artifact['hash']}")))
        verified = matches(job["name"], artifact["text"], evidence, receipt)
        decision = preview_settlement(
            evaluator,
            evaluator,
            index + 2,
            scope := SCOPE[job["operation"]],
            job["budget"],
            receipt,
            mandates,
            receipts,
            now,
        )
        if decision[0] and not verified[0]:
            decision = verified
        calls.append(
            _call(
                "settle",
                EVALUATOR,
                evaluator,
                {
                    "id": index + 2,
                    "operation": scope,
                    "cost": job["budget"],
                    "receipt": list(receipt),
                    "evidence": evidence,
                },
                0,
                decision,
                protocol_version,
            )
        )
        if decision[0]:
            receipts.add(receipt)
    return calls


def _revocation_blocks(mandate: dict, by_id: dict[int, dict], deadline_ms: int) -> bool:
    """Fail closed when this mandate or an ancestor is revoked past its grace window."""
    current: dict | None = mandate
    seen: set[int] = set()
    while current is not None:
        mid = int(current["id"])
        if mid in seen:
            return True
        seen.add(mid)
        if current.get("revoked"):
            revoked_at = current.get("revoked_at")
            grace = int(current.get("claim_grace_ms") or 0)
            if revoked_at is None or deadline_ms > int(revoked_at) + grace:
                return True
        parent = current.get("parent")
        current = None if parent is None else by_id.get(int(parent))
    return False


def vouchers_from_snapshot(
    snapshot,
    claims: list[dict],
    claim_deadline: str,
    *,
    contract_index: int | None = None,
    contract_subindex: int = 0,
    network_id: int | None = None,
) -> list[dict]:
    """Construct executable v2 `settleWithVoucher` payloads strictly from finalized v2 on-chain state.

    This is the SOLE path allowed to produce `executable=True` vouchers.
    Refuses v1 snapshots, non-indexer snapshots, missing finalized block hashes,
    and network_id mismatches against on-chain `getTotals`.
    """
    if getattr(snapshot, "version", "v1") != "v2":
        raise ValueError(
            f"settleWithVoucher requires a v2 contract (snapshot reports version={getattr(snapshot, 'version', 'v1')!r})"
        )
    if getattr(snapshot, "source", "") != "grpc-v2-indexer":
        raise ValueError(
            f"executable vouchers require a verified grpc-v2-indexer snapshot (got source={getattr(snapshot, 'source', '')!r})"
        )
    block = str(getattr(snapshot, "block", "") or "")
    if len(block) != 64 or any(c not in "0123456789abcdefABCDEF" for c in block):
        raise ValueError("executable vouchers require a 64-hex finalized snapshot block hash")
    module = str(getattr(snapshot, "module", "") or "")
    if len(module) != 64 or any(c not in "0123456789abcdefABCDEF" for c in module):
        raise ValueError("executable vouchers require the snapshot module reference")

    snap_index = getattr(snapshot, "contract_index", None)
    snap_sub = getattr(snapshot, "contract_subindex", None)
    if snap_index is None or snap_sub is None or int(snap_index) <= 0:
        raise ValueError("executable vouchers require the snapshot contract address")
    if contract_index is not None and int(contract_index) != int(snap_index):
        raise ValueError(
            f"refusing to override snapshot contract {snap_index} with explicit contract_index {contract_index}"
        )
    if int(contract_subindex) != int(snap_sub):
        raise ValueError(
            f"refusing to override snapshot subindex {snap_sub} with explicit contract_subindex {contract_subindex}"
        )
    idx = int(snap_index)

    totals = getattr(snapshot, "totals", None)
    if not isinstance(totals, dict) or "network_id" not in totals:
        raise ValueError("executable vouchers require on-chain network_id")
    onchain_net = int(totals["network_id"])
    if network_id is not None and network_id != onchain_net:
        raise ValueError(f"network_id mismatch: caller passed {network_id}, on-chain totals report {onchain_net}")
    resolved_net = onchain_net

    by_id = {int(m["id"]): m for m in snapshot.mandates}
    deadline_ms = iso_to_millis(claim_deadline)
    out = []
    for claim in claims:
        mid = int(claim["mandate_id"])
        mandate = by_id.get(mid)
        if mandate is None:
            raise ValueError(f"mandate {mid} not found in finalized snapshot")
        if mandate.get("closed"):
            raise ValueError(f"mandate {mid} is already closed")
        if _revocation_blocks(mandate, by_id, deadline_ms):
            raise ValueError(f"mandate {mid} is revoked and outside its claim grace window")
        expires = parse_time(str(mandate.get("expires") or ""))
        if expires is None or deadline_ms > int(expires.timestamp() * 1000):
            raise ValueError(f"claim deadline is after mandate {mid} expiry or expiry is missing")
        if not mandate.get("holder"):
            raise ValueError(f"mandate {mid} is missing its holder")
        op = int(claim["operation"])
        if op == 0 or (op & int(mandate["scope"])) != op:
            raise ValueError(f"operation {op} outside mandate {mid} scope {mandate['scope']}")
        cost = int(claim["cost"])
        if cost <= 0 or cost > int(mandate["available"]):
            raise ValueError(f"cost {cost} exceeds mandate {mid} available {mandate['available']}")
        evaluator = mandate.get("evaluator")
        if not evaluator:
            raise ValueError(f"mandate {mid} missing v2 evaluator field")
        voucher = SettlementVoucher(
            network_id=resolved_net,
            contract_index=idx,
            contract_subindex=contract_subindex,
            mandate_id=mid,
            operation=op,
            cost=cost,
            receipt=bytes.fromhex(claim["receipt_hex"]),
            evidence=bytes.fromhex(claim["evidence_hex"]),
            claim_deadline_ms=deadline_ms,
        )
        request = voucher.signing_request(
            evaluator=str(evaluator),
            submitter=str(mandate["holder"]),
            preview_only=False,
            target_contract_version="v2",
            snapshot_block=block,
        )
        request["module_ref"] = module.lower()
        request["network_id"] = resolved_net
        out.append(request)
    return out


def voucher_plan(
    report: dict,
    claim_deadline: str,
    accounts: dict[str, str] | None = None,
    contract_index: int | None = None,
    contract_subindex: int = 0,
    *,
    contract_version: str = "v2",
    network_id: int = NETWORK_TESTNET,
) -> list[dict]:
    """Build NON-EXECUTABLE simulated v2 voucher previews for offline reference workflows.

    ALWAYS marks `preview_only=True` and `executable=False` because simulated
    mandate IDs (`index + 2`) are not finalized on-chain state. To build an
    executable voucher for signing or submission, use `vouchers_from_snapshot()`.
    """
    if contract_version != "v2":
        raise ValueError(
            f"settleWithVoucher requires a v2 contract (refusing to build voucher for {contract_version!r})"
        )
    bound = accounts or {}

    def account(role: str) -> str:
        return bound.get(role, role)

    idx = 0 if contract_index is None else contract_index
    deadline_ms = iso_to_millis(claim_deadline)
    evaluator = account(EVALUATOR)
    artifacts = {item["role"]: item for item in report["artifacts"]}

    requests = []
    for index, job in enumerate(plan()):
        artifact = artifacts[job["holder"]]
        evidence_bytes = bytes.fromhex(artifact["hash"])
        receipt_bytes = bytes.fromhex(digest(f"{job['name']}:{artifact['hash']}"))
        voucher = SettlementVoucher(
            network_id=network_id,
            contract_index=idx,
            contract_subindex=contract_subindex,
            mandate_id=index + 2,
            operation=SCOPE[job["operation"]],
            cost=job["budget"],
            receipt=receipt_bytes,
            evidence=evidence_bytes,
            claim_deadline_ms=deadline_ms,
        )
        requests.append(
            voucher.signing_request(
                evaluator=evaluator,
                submitter=account(job["holder"]),
                preview_only=True,
                target_contract_version="v2",
                snapshot_block=None,
            )
        )
    return requests
