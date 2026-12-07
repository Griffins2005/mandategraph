from datetime import datetime, timezone

from app.parameters import parse_time, valid_receipt

MICRO = 1_000_000
ROOT_BUDGET = 100 * MICRO
CHILD_BUDGET = 60 * MICRO
SETTLED = 25 * MICRO


def _by_id(mandates: list[dict]) -> dict[int, dict]:
    return {mandate["id"]: mandate for mandate in mandates}


def invariants(snapshot) -> list[dict]:
    v2 = getattr(snapshot, "version", "v1") == "v2"
    checks = []
    for mandate in snapshot.mandates:
        refunded = int(mandate.get("refunded") or 0)
        if v2:
            committed = mandate["spent"] + refunded + mandate["allocated"]
            raw = mandate["budget"] - mandate["spent"] - refunded - mandate["allocated"]
            expected = 0 if mandate.get("closed") else raw
            ok = committed <= mandate["budget"] and mandate["available"] == expected
        else:
            committed = mandate["spent"] + mandate["allocated"]
            ok = committed <= mandate["budget"] and mandate["available"] == mandate["budget"] - committed
        checks.append(
            {
                "name": f"mandate {mandate['id']} conserves its budget",
                "ok": ok,
                "detail": f"spent {mandate['spent']} + reserved {mandate['allocated']} of {mandate['budget']}",
            }
        )
    derived = 0
    for mandate in snapshot.mandates:
        if mandate["parent"] is None:
            refunded = int(mandate.get("refunded") or 0) if v2 else 0
            derived += mandate["budget"] - mandate["spent"] - refunded
        elif not mandate["closed"]:
            derived -= mandate["spent"]
    checks.append(
        {
            "name": "contract balance matches the open spend",
            "ok": derived == snapshot.balance,
            "detail": f"derived {derived}, contract holds {snapshot.balance}",
        }
    )
    return checks


def _closed_v2(snapshot) -> list[dict]:
    found = _by_id(snapshot.mandates)
    root = found.get(1)
    child = found.get(2)
    checks = [
        {
            "name": "contract refunded",
            "ok": snapshot.balance == 0,
            "detail": f"balance {snapshot.balance}",
        }
    ]
    if root is None or child is None:
        checks.append({"name": "deployment mandates present", "ok": False, "detail": "mandate 1 or 2 is missing"})
        return checks
    refunded = int(root.get("refunded") or 0)
    checks.extend(
        [
            {
                "name": "root resolved",
                "ok": (
                    root["closed"]
                    and root["revoked"]
                    and root["allocated"] == 0
                    and root["spent"] + refunded == root["budget"]
                    and refunded == 75_000_000
                ),
                "detail": f"settled {root['spent']}, refunded {refunded}",
            },
            {
                "name": "child payment kept",
                "ok": (
                    child["closed"]
                    and child["parent"] == 1
                    and child["spent"] == SETTLED
                    and child["budget"] == CHILD_BUDGET
                    and child["available"] == 0
                ),
                "detail": f"spent {child['spent']} of budget {child['budget']}",
            },
        ]
    )
    return checks


def closed_workflow(snapshot) -> list[dict]:
    if getattr(snapshot, "version", "v1") == "v2":
        return _closed_v2(snapshot)
    found = _by_id(snapshot.mandates)
    root = found.get(1)
    child = found.get(2)
    checks = [
        {
            "name": "contract refunded",
            "ok": snapshot.balance == 0,
            "detail": f"balance {snapshot.balance}",
        }
    ]
    if root is None or child is None:
        checks.append({"name": "deployment mandates present", "ok": False, "detail": "mandate 1 or 2 is missing"})
        return checks
    checks.extend(
        [
            {
                "name": "root resolved",
                "ok": root["closed"] and root["revoked"] and root["spent"] == ROOT_BUDGET and root["allocated"] == 0,
                "detail": f"spent {root['spent']}, closed {root['closed']}",
            },
            {
                "name": "child payment kept",
                "ok": (
                    child["closed"]
                    and child["parent"] == 1
                    and child["spent"] == SETTLED
                    and child["budget"] == CHILD_BUDGET
                ),
                "detail": f"spent {child['spent']} of budget {child['budget']}",
            },
        ]
    )
    return checks


MAX_DEPTH = 8


def _inactive(mandate: dict, mandates: list[dict], now: datetime) -> str | None:
    by_id = _by_id(mandates)
    current = mandate
    seen: set[int] = set()
    depth = 0
    while current is not None:
        if current["id"] in seen or depth >= MAX_DEPTH:
            return "depth exceeded"
        seen.add(current["id"])
        depth += 1
        if current["closed"] or current["revoked"]:
            return "inactive"
        expires = parse_time(current["expires"])
        if expires is None:
            return "invalid expiration"
        if expires <= now.astimezone(timezone.utc):
            return "mandate is expired"
        parent = current["parent"]
        if parent is None:
            return None
        current = by_id.get(parent)
        if current is None:
            return "unknown mandate"
    return "unknown mandate"


def ancestor_status(mandate: dict, mandates: list[dict], now: datetime) -> str | None:
    parent_id = mandate.get("parent")
    if parent_id is None:
        return None
    parent = _by_id(mandates).get(parent_id)
    if parent is None:
        return "unknown mandate"
    return _inactive(parent, mandates, now)


def settle(
    sender: str,
    evaluator: str,
    mandate: dict | None,
    mandates: list[dict],
    operation: int,
    cost: int,
    receipt: tuple[int, ...],
    receipts: set[tuple[int, ...]],
    now: datetime,
) -> tuple[bool, str]:
    if sender != evaluator:
        return False, "evaluator required"
    if not valid_receipt(receipt):
        return False, "invalid receipt"
    if receipt in receipts:
        return False, "duplicate receipt"
    if mandate is None:
        return False, "unknown mandate"
    inactive = _inactive(mandate, mandates, now)
    if inactive is not None:
        return False, inactive
    return authorize(mandate, operation, cost, now)


def authorize(mandate: dict | None, operation: int, cost: int, now: datetime) -> tuple[bool, str]:
    if mandate is None:
        return False, "unknown mandate"
    if mandate["closed"]:
        return False, "mandate is closed"
    if mandate["revoked"]:
        return False, "mandate is revoked"
    expires = parse_time(mandate["expires"])
    if expires is None:
        return False, "invalid expiration"
    if expires <= now.astimezone(timezone.utc):
        return False, "mandate is expired"
    if operation <= 0 or mandate["scope"] & operation != operation:
        return False, "operation is outside the mandate scope"
    if cost <= 0:
        return False, "amount must be positive"
    if cost > mandate["available"]:
        return False, "budget exceeded"
    return True, "authorized"
