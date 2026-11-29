from datetime import datetime, timezone

from app.parameters import account_address, parse_time
from app.policy import MAX_DEPTH, _inactive, settle

Decision = tuple[bool, str]


def _accounts(*values: str) -> Decision | None:
    if any(not account_address(value) for value in values):
        return False, "invalid account"
    return None


def _find(mandates: list[dict], mandate_id: int) -> dict | None:
    return next((mandate for mandate in mandates if mandate["id"] == mandate_id), None)


def _depth(mandate: dict, mandates: list[dict]) -> int | None:
    by_id = {item["id"]: item for item in mandates}
    current: dict | None = mandate
    seen: set[int] = set()
    depth = 0
    while current is not None:
        if current["id"] in seen or depth >= MAX_DEPTH:
            return None
        seen.add(current["id"])
        depth += 1
        parent = current["parent"]
        current = by_id.get(parent) if parent is not None else None
        if parent is not None and current is None:
            return None
    return depth


def preview_register(sender: str, agent: str, owner: str, agents: set[str]) -> Decision:
    invalid = _accounts(sender, agent)
    if invalid is not None:
        return invalid
    if sender != owner:
        return False, "owner required"
    if agent in agents:
        return False, "already registered"
    return True, "authorized"


def preview_root(
    sender: str,
    holder: str,
    scope: int,
    budget: int,
    expires: str,
    owner: str,
    agents: set[str],
    now: datetime,
) -> Decision:
    invalid = _accounts(sender, holder)
    if invalid is not None:
        return invalid
    if sender != owner:
        return False, "owner required"
    if budget <= 0:
        return False, "amount must be positive"
    if holder not in agents:
        return False, "unknown agent"
    if scope == 0:
        return False, "invalid scope"
    expiry = parse_time(expires)
    if expiry is None or expiry <= now.astimezone(timezone.utc):
        return False, "invalid expiration"
    return True, "authorized"


def preview_delegate(
    sender: str,
    parent_id: int,
    holder: str,
    scope: int,
    budget: int,
    expires: str,
    mandates: list[dict],
    agents: set[str],
    now: datetime,
) -> Decision:
    invalid = _accounts(sender, holder)
    if invalid is not None:
        return invalid
    parent = _find(mandates, parent_id)
    if parent is None:
        return False, "unknown mandate"
    inactive = _inactive(parent, mandates, now)
    if inactive is not None:
        return False, inactive
    if sender != parent["holder"]:
        return False, "unauthorized"
    if not parent["delegable"]:
        return False, "delegation disabled"
    depth = _depth(parent, mandates)
    if depth is None or depth >= MAX_DEPTH:
        return False, "depth exceeded"
    if holder not in agents:
        return False, "unknown agent"
    if scope == 0 or parent["scope"] & scope != scope:
        return False, "scope escalation"
    child_expiry = parse_time(expires)
    parent_expiry = parse_time(parent["expires"])
    if child_expiry is None or parent_expiry is None or child_expiry <= now.astimezone(timezone.utc):
        return False, "invalid expiration"
    if child_expiry > parent_expiry:
        return False, "expiration escalation"
    if budget <= 0:
        return False, "amount must be positive"
    if budget > parent["available"]:
        return False, "budget exceeded"
    return True, "authorized"


def preview_settlement(
    sender: str,
    evaluator: str,
    mandate_id: int,
    operation: int,
    cost: int,
    receipt: tuple[int, ...],
    mandates: list[dict],
    receipts: set[tuple[int, ...]],
    now: datetime,
) -> Decision:
    invalid = _accounts(sender, evaluator)
    if invalid is not None:
        return invalid
    mandate = _find(mandates, mandate_id)
    return settle(sender, evaluator, mandate, mandates, operation, cost, receipt, receipts, now)


def preview_revoke(sender: str, mandate_id: int, mandates: list[dict], owner: str) -> Decision:
    invalid = _accounts(sender)
    if invalid is not None:
        return invalid
    mandate = _find(mandates, mandate_id)
    if mandate is None:
        return False, "unknown mandate"
    if sender != owner and sender != mandate["issuer"]:
        return False, "unauthorized"
    if mandate["revoked"] or mandate["closed"]:
        return False, "already revoked"
    return True, "authorized"


def preview_close(
    sender: str,
    mandate_id: int,
    mandates: list[dict],
    owner: str,
    now: datetime,
) -> Decision:
    invalid = _accounts(sender)
    if invalid is not None:
        return invalid
    mandate = _find(mandates, mandate_id)
    if mandate is None:
        return False, "unknown mandate"
    if sender != owner and sender != mandate["issuer"]:
        return False, "unauthorized"
    if mandate["closed"]:
        return False, "already revoked"
    if mandate["allocated"] != 0:
        return False, "children outstanding"
    if _inactive(mandate, mandates, now) is None:
        return False, "not closable"
    parent_id = mandate["parent"]
    if parent_id is not None:
        parent = _find(mandates, parent_id)
        if parent is None:
            return False, "unknown mandate"
        if parent["closed"]:
            return False, "inactive"
    return True, "authorized"
