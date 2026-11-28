import json
import sys

ROOT_BUDGET = 100_000_000
PARENT_SCOPE = 3


def reserve(root_budget: int, parent_scope: int, requests: list[dict]) -> dict:
    if root_budget <= 0:
        raise ValueError("root budget must be positive")
    if parent_scope <= 0:
        raise ValueError("parent scope must be positive")
    reserved = 0
    accepted = []
    rejected = None
    for index, raw in enumerate(requests):
        name = str(raw.get("name", "")).strip() or f"request {index + 1}"
        budget = int(raw["budget"])
        scope = int(raw["scope"])
        entry = {"name": name, "budget": budget, "scope": scope}
        if budget <= 0:
            rejected = {**entry, "reason": "amount must be positive", "available": root_budget - reserved}
            break
        if scope <= 0 or parent_scope & scope != scope:
            rejected = {**entry, "reason": "scope escalation", "available": root_budget - reserved}
            break
        if reserved + budget > root_budget:
            rejected = {**entry, "reason": "budget exceeded", "available": root_budget - reserved}
            break
        reserved += budget
        accepted.append(entry)
    return {
        "ok": rejected is None,
        "root_budget": root_budget,
        "reserved": reserved,
        "available": root_budget - reserved,
        "accepted": accepted,
        "rejected": rejected,
    }


def main() -> None:
    raw = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
    payload = json.loads(raw)
    result = reserve(
        int(payload.get("root_budget", ROOT_BUDGET)),
        int(payload.get("parent_scope", PARENT_SCOPE)),
        payload.get("requests", []),
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
