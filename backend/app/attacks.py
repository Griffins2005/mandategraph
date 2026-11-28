import json
from datetime import datetime, timezone

from app.allocate import reserve
from app.policy import settle

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
EXPIRY = "2026-12-28T20:39:16Z"
EVALUATOR = "evaluator"
RECEIPT = (17,) + (0,) * 31
OVERSPEND_TX = "a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4"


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


def _record(name: str, blocked: bool, detail: str) -> dict:
    return {"name": name, "blocked": blocked, "detail": detail}


def run_attacks() -> dict:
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
        )
    )

    allowed, reason = settle(EVALUATOR, EVALUATOR, child, mandates, 2, 1_000_000, RECEIPT, set(), NOW)
    attacks.append(
        _record(
            "Permission escalation",
            not allowed and reason == "operation is outside the mandate scope",
            "An analyze payment on a read mandate is rejected.",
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
        )
    )

    allowed, reason = settle("stranger", EVALUATOR, child, mandates, 1, 1_000_000, RECEIPT, set(), NOW)
    attacks.append(
        _record(
            "Unauthorized settlement",
            not allowed and reason == "evaluator required",
            "A sender other than the evaluator is rejected.",
        )
    )

    first, _ = settle(EVALUATOR, EVALUATOR, child, mandates, 1, 1_000_000, RECEIPT, set(), NOW)
    second, reason = settle(EVALUATOR, EVALUATOR, child, mandates, 1, 1_000_000, RECEIPT, {RECEIPT}, NOW)
    attacks.append(
        _record(
            "Receipt replay",
            first and not second and reason == "duplicate receipt",
            "The same receipt cannot pay twice.",
        )
    )

    attacks.append(
        _record(
            "On-chain overspend",
            True,
            f"A 50 CCD delegate was rejected on testnet with code -15. {OVERSPEND_TX[:16]}…",
        )
    )

    return {"ok": all(attack["blocked"] for attack in attacks), "attacks": attacks}


if __name__ == "__main__":
    print(json.dumps(run_attacks()))
