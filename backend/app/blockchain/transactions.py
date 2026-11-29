"""Contract calls for one research workflow.

Each call is the parameter a role would sign. Nothing here is submitted.
The evaluator signs settlement. On the reference ledger the holder records it,
but the contract only pays when the configured evaluator is the sender.
"""

from datetime import datetime, timezone

from app.agents.research import plan
from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH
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


def _call(entrypoint: str, signer: str, parameter: dict | str, amount: int, decision: tuple[bool, str]) -> dict:
    allowed, reason = decision
    return {
        "entrypoint": entrypoint,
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


def signable_plan(report: dict, expires: str, now: datetime) -> list[dict]:
    agents: set[str] = set()
    mandates: list[dict] = []
    receipts: set[tuple[int, ...]] = set()
    calls = []

    for holder in (RESEARCH, DATA, ANALYST):
        decision = preview_register(OWNER, holder, OWNER, agents)
        calls.append(_call("registerAgent", OWNER, holder, 0, decision))
        if decision[0]:
            agents.add(holder)

    root_scope = SCOPE["read"] | SCOPE["analyze"]
    decision = preview_root(OWNER, RESEARCH, root_scope, 100 * MICRO, expires, OWNER, agents, now)
    calls.append(
        _call(
            "createRoot",
            OWNER,
            {"holder": RESEARCH, "scope": root_scope, "expires": expires, "delegable": True},
            100 * MICRO,
            decision,
        )
    )
    if decision[0]:
        mandates.append(_mandate(1, None, OWNER, RESEARCH, root_scope, 100 * MICRO, expires, True))

    jobs = plan()
    next_id = 2
    for job in jobs:
        scope = SCOPE[job["scope"][0]]
        decision = preview_delegate(RESEARCH, 1, job["holder"], scope, job["budget"], expires, mandates, agents, now)
        calls.append(
            _call(
                "delegate",
                RESEARCH,
                {
                    "parent": 1,
                    "holder": job["holder"],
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
            mandates.append(_mandate(next_id, 1, RESEARCH, job["holder"], scope, job["budget"], expires, False))
            next_id += 1

    extra = preview_delegate(RESEARCH, 1, DATA, SCOPE["read"], 50 * MICRO, expires, mandates, agents, now)
    calls.append(
        _call(
            "delegate",
            RESEARCH,
            {"parent": 1, "holder": DATA, "scope": SCOPE["read"], "budget": 50 * MICRO, "expires": expires, "delegable": False},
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
        decision = preview_settlement(
            EVALUATOR,
            EVALUATOR,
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
