"""Choose the repository-inspection jobs from one commissioned objective.

The choice depends on the operations and the budget. It is a deterministic
policy, not a model. It does not sign or submit a transaction.
"""

from __future__ import annotations

MIN_BUDGET = 1_000
ALLOWED = frozenset({"inspect", "subcontract"})


def plan_objective(objective: dict) -> dict:
    repository = str(objective.get("repository") or "").strip()
    commit = str(objective.get("commit") or "").strip()
    try:
        budget = int(objective.get("budget"))
    except (TypeError, ValueError):
        return {"ok": False, "reason": "budget must be an integer number of microCCD"}
    operations = [str(item) for item in objective.get("operations") or []]
    if not repository or ".." in repository.split("/") or repository.startswith("/"):
        return {"ok": False, "reason": "repository must be a path inside this checkout"}
    if not commit:
        return {"ok": False, "reason": "commit is required"}
    if budget < MIN_BUDGET:
        return {"ok": False, "reason": f"budget {budget} is below the minimum mandate of {MIN_BUDGET} microCCD"}
    unknown = [item for item in operations if item not in ALLOWED]
    if unknown:
        return {"ok": False, "reason": f"operation not permitted: {unknown[0]}"}
    if "inspect" not in operations:
        return {"ok": False, "reason": "repository inspection is required"}

    subcontract = "subcontract" in operations
    if not subcontract:
        return {
            "ok": True,
            "repository": repository,
            "commit": commit,
            "budget": budget,
            "depth": 1,
            "jobs": [
                {
                    "name": "inspection",
                    "holder": "worker",
                    "role": "worker",
                    "budget": budget,
                    "scope": ["inspect"],
                    "glob": (objective.get("acceptance") or {}).get("glob") or "*.rs",
                }
            ],
        }

    worker_budget = budget // 2
    sub_budget = worker_budget // 2
    if worker_budget < MIN_BUDGET or sub_budget < MIN_BUDGET or worker_budget > budget:
        return {
            "ok": False,
            "reason": "budget cannot fund an orchestrator, a worker, and a smaller subcontract",
        }
    acceptance = objective.get("acceptance") or {}
    return {
        "ok": True,
        "repository": repository,
        "commit": commit,
        "budget": budget,
        "depth": 2,
        "retained_by_orchestrator": budget - worker_budget,
        "retained_by_worker": worker_budget - sub_budget,
        "jobs": [
            {
                "name": "worker",
                "holder": "worker",
                "role": "worker",
                "budget": worker_budget,
                "scope": ["inspect"],
                "glob": acceptance.get("glob") or "*.rs",
            },
            {
                "name": "subcontractor",
                "holder": "subcontractor",
                "role": "subcontractor",
                "parent": "worker",
                "budget": sub_budget,
                "scope": ["inspect"],
                "glob": acceptance.get("subcontract_glob") or "errors.rs",
            },
        ],
    }
