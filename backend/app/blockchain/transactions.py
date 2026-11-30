"""Contract calls for one research workflow.

Each call is the parameter a role would sign. Nothing here is submitted.
The evaluator signs settlement. On the reference ledger the holder records it,
but the contract only pays when the configured evaluator is the sender.
"""

from datetime import datetime, timezone

from app.agents.research import plan
from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH
from app.blockchain.vouchers import SettlementVoucher, iso_to_millis
from app.deployment import CONTRACT
from app.evidence.artifacts import digest
from app.evidence.verification import matches
from app.preview import preview_delegate, preview_register, preview_root, preview_settlement

MICRO = 1_000_000
SCOPE = {"read": 1, "analyze": 2}


def as_bytes(hex_hash: str) -> list[int]:
    raw = bytes.fromhex(hex_hash)
    if len(raw) != 32:
        raise ValueError("hash must be 32 bytes")
    return list(raw)


def _call(entrypoint: str, role: str, signer: str, parameter: dict | str, amount: int, decision: tuple[bool, str]) -> dict:
    allowed, reason = decision
    return {
        "entrypoint": entrypoint,
        "role": role,
        "signer": signer,
        "amount": amount,
        "parameter": parameter,
        "authorized": allowed,
        "reason": reason,
        "submitted": False,
    }


def _mandate(mandate_id: int, parent: int | None, issuer: str, holder: str, scope: int, budget: int, expires: str, delegable: bool) -> dict:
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


def signable_plan(report: dict, expires: str, now: datetime, accounts: dict[str, str] | None = None) -> list[dict]:
    bound = accounts or {}

    def account(role: str) -> str:
        return bound.get(role, role)

    owner = account(OWNER)
    research = account(RESEARCH)
    agents: set[str] = set()
    mandates: list[dict] = []
    receipts: set[tuple[int, ...]] = set()
    calls = []

    for role in (RESEARCH, DATA, ANALYST):
        holder = account(role)
        decision = preview_register(owner, holder, owner, agents)
        calls.append(_call("registerAgent", OWNER, owner, holder, 0, decision))
        if decision[0]:
            agents.add(holder)

    root_scope = SCOPE["read"] | SCOPE["analyze"]
    decision = preview_root(owner, research, root_scope, 100 * MICRO, expires, owner, agents, now)
    calls.append(
        _call(
            "createRoot",
            OWNER,
            owner,
            {"holder": research, "scope": root_scope, "expires": expires, "delegable": True},
            100 * MICRO,
            decision,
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
                {
                    "parent": 1,
                    "holder": holder,
                    "scope": scope,
                    "budget": job["budget"],
                    "expires": expires,
                    "delegable": False,
                },
                0,
                decision,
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
            {
                "parent": 1,
                "holder": account(DATA),
                "scope": SCOPE["read"],
                "budget": 50 * MICRO,
                "expires": expires,
                "delegable": False,
            },
            0,
            extra,
        )
    )

    artifacts = {item["role"]: item for item in report["artifacts"]}
    for index, job in enumerate(jobs):
        artifact = artifacts[job["holder"]]
        evidence = as_bytes(artifact["hash"])
        receipt = tuple(as_bytes(digest(f"{job['name']}:{artifact['hash']}")))
        verified = matches(job["name"], artifact["text"], evidence, receipt)
        evaluator = account(EVALUATOR)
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
            )
        )
        if decision[0]:
            receipts.add(receipt)
    return calls


def voucher_plan(
    report: dict,
    claim_deadline: str,
    accounts: dict[str, str] | None = None,
    contract_index: int | None = None,
    contract_subindex: int | None = None,
) -> list[dict]:
    """Build unsigned v2 `settleWithVoucher` signing requests for each verified job."""
    bound = accounts or {}

    def account(role: str) -> str:
        return bound.get(role, role)

    idx = CONTRACT["index"] if contract_index is None else contract_index
    sub = CONTRACT["subindex"] if contract_subindex is None else contract_subindex
    deadline_ms = iso_to_millis(claim_deadline)
    evaluator = account(EVALUATOR)
    artifacts = {item["role"]: item for item in report["artifacts"]}

    requests = []
    for index, job in enumerate(plan()):
        artifact = artifacts[job["holder"]]
        evidence_bytes = bytes.fromhex(artifact["hash"])
        receipt_bytes = bytes.fromhex(digest(f"{job['name']}:{artifact['hash']}"))
        voucher = SettlementVoucher(
            contract_index=idx,
            contract_subindex=sub,
            mandate_id=index + 2,
            operation=SCOPE[job["operation"]],
            cost=job["budget"],
            receipt=receipt_bytes,
            evidence=evidence_bytes,
            claim_deadline_ms=deadline_ms,
        )
        requests.append(voucher.signing_request(evaluator=evaluator, submitter=account(job["holder"])))
    return requests
