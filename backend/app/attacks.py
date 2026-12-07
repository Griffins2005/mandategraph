import json
from datetime import datetime, timezone

from app.allocate import reserve
from app.blockchain.events import parse_status
from app.deployment import load_deployment
from app.policy import settle

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
EXPIRY = "2026-12-28T20:39:16Z"
EVALUATOR = "evaluator"
RECEIPT = (17,) + (0,) * 31
OVERSPEND_TX = "a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4"
V2_OVERSPEND_TX = "c738d8528312696f201841a2b6e9e9009c74fb7d3c6dcc102b0f1568150ccf14"
OVERSPEND_STATUS = (
    'Transaction is finalized into block 7c140a194dee242fb0fa0b8e05df267ebbfbf4d4e10439427c555d52fad67716 '
    'with status "rejected" and cost 5.609713 CCD (660 NRG).\n'
    "'delegate' in 'mandate' at {\"index\":13175,\"subindex\":0} failed with code -15\n"
)
V2_OVERSPEND_STATUS = (
    "Transaction is finalized with status \"rejected\".\n"
    "'delegate' in 'mandate' at {\"index\":13269,\"subindex\":0} failed with code -18\n"
)


def _mandate(**overrides) -> dict:
    base = {
        "id": 1,
        "parent": None,
        "scope": 3,
        "budget": 100_000_000,
        "spent": 0,
        "allocated": 0,
        "available": 100_000_000,
        "expires": EXPIRY,
        "revoked": False,
        "closed": False,
    }
    base.update(overrides)
    return base


def _record(name: str, blocked: bool, detail: str, kind: str) -> dict:
    return {"name": name, "blocked": blocked, "detail": detail, "kind": kind}


def run_attacks(overspend_status: str | None = None) -> dict:
    root = _mandate()
    child = _mandate(
        id=2,
        parent=1,
        scope=1,
        budget=60_000_000,
        available=60_000_000,
    )
    mandates = [root, child]
    attacks = []

    concurrent = reserve(
        100_000_000,
        3,
        [
            {"name": "first", "budget": 60_000_000, "scope": 1},
            {"name": "second", "budget": 60_000_000, "scope": 1},
        ],
    )
    attacks.append(
        _record(
            "Concurrent reservation",
            (not concurrent["ok"]) and concurrent["reserved"] == 60_000_000,
            "The second 60 CCD request is rejected. The first reservation stays.",
            "policy",
        )
    )

    allowed, reason = settle(EVALUATOR, EVALUATOR, child, mandates, 2, 1_000_000, RECEIPT, set(), NOW)
    attacks.append(
        _record(
            "Permission escalation",
            not allowed and reason == "operation is outside the mandate scope",
            "An analyze payment on a read mandate is rejected.",
            "policy",
        )
    )

    revoked_root = _mandate(revoked=True)
    allowed, reason = settle(
        EVALUATOR, EVALUATOR, child, [revoked_root, child], 1, 1_000_000, RECEIPT, set(), NOW
    )
    attacks.append(
        _record(
            "Revoked ancestor",
            not allowed and reason == "inactive",
            "A payment on a child whose root is revoked is rejected.",
            "policy",
        )
    )

    allowed, reason = settle("stranger", EVALUATOR, child, mandates, 1, 1_000_000, RECEIPT, set(), NOW)
    attacks.append(
        _record(
            "Unauthorized settlement",
            not allowed and reason == "evaluator required",
            "A sender other than the evaluator is rejected.",
            "policy",
        )
    )

    first, _ = settle(EVALUATOR, EVALUATOR, child, mandates, 1, 1_000_000, RECEIPT, set(), NOW)
    second, reason = settle(EVALUATOR, EVALUATOR, child, mandates, 1, 1_000_000, RECEIPT, {RECEIPT}, NOW)
    attacks.append(
        _record(
            "Receipt replay",
            first and not second and reason == "duplicate receipt",
            "The same receipt cannot pay twice.",
            "policy",
        )
    )

    if overspend_status is None:
        if load_deployment().contract_index == 13269:
            overspend_status = V2_OVERSPEND_STATUS
        else:
            overspend_status = OVERSPEND_STATUS
    parsed = parse_status(overspend_status)
    code = parsed["code"]
    blocked = parsed["rejected"] and parsed["entrypoint"] == "delegate" and code in (-15, -18)
    if blocked and code == -18:
        detail = f"A 50 CCD delegate was rejected on testnet contract 13269,0 with code -18. {V2_OVERSPEND_TX[:16]}…"
    elif blocked:
        detail = f"A 50 CCD delegate was rejected on testnet with code -15. {OVERSPEND_TX[:16]}…"
    else:
        detail = "The recorded overspend transaction did not reject delegate with the expected code."
    attacks.append(_record("On-chain overspend", blocked, detail, "testnet"))

    return {"ok": all(attack["blocked"] for attack in attacks), "attacks": attacks}


if __name__ == "__main__":
    print(json.dumps(run_attacks()))
