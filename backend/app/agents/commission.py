"""Run one repository-inspection commission without signing or broadcasting.

The orchestrator selects jobs from the objective. The worker and, when asked,
the subcontractor read git objects. The evaluator re-reads those objects with
a separate git command. No voucher is built until a finalized mandate id exists.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.agents.planner import plan_objective
from app.agents.repo_audit_service import AuditTask, evaluate_deliverable, execute_worker_task
from app.deployment import REPO


def _target(repository: str) -> Path:
    path = (REPO / repository).resolve()
    root = REPO.resolve()
    if path != root and root not in path.parents:
        raise ValueError("repository escapes this checkout")
    if not path.is_dir():
        raise ValueError(f"repository path is not a directory: {repository}")
    return path


def _task(job: dict, target: Path, commit: str, acceptance: dict) -> AuditTask:
    return AuditTask(
        task_id=str(job["name"]),
        target_dir=target,
        glob_patterns=(str(job.get("glob") or "*.rs"),),
        max_unsafe_occurrences=int(acceptance.get("max_unsafe", 0)),
        commit=commit,
    )


def _one(job: dict, target: Path, commit: str, acceptance: dict) -> dict:
    task = _task(job, target, commit, acceptance)
    delivered = execute_worker_task(task, mandate_id=0)
    accepted, reason = evaluate_deliverable(
        task,
        mandate_id=0,
        canonical_json=delivered.canonical_json,
        claimed_evidence_hex=delivered.evidence_hex,
        claimed_receipt_hex=delivered.receipt_hex,
    )
    return {
        "name": job["name"],
        "holder": job["holder"],
        "budget": job["budget"],
        "accepted": accepted,
        "reason": reason,
        "commit": delivered.report.get("commit"),
        "file_count": delivered.report.get("file_count"),
        "evidence_hex": delivered.evidence_hex,
        "receipt_hex": delivered.receipt_hex,
        "canonical_json": delivered.canonical_json,
    }


def run_commission(objective: dict) -> dict:
    planned = plan_objective(objective)
    if not planned["ok"]:
        return {
            "ok": False,
            "status": "rejected",
            "execution": "repository-inspection",
            "chain_submitted": False,
            "reason": planned["reason"],
            "plan": planned,
        }
    acceptance = objective.get("acceptance") or {}
    try:
        target = _target(planned["repository"])
        artifacts = [_one(job, target, planned["commit"], acceptance) for job in planned["jobs"]]
    except (OSError, ValueError, RuntimeError) as error:
        return {
            "ok": False,
            "status": "rejected",
            "execution": "repository-inspection",
            "chain_submitted": False,
            "reason": str(error),
            "plan": planned,
        }

    incorporated = None
    if planned["depth"] == 2 and len(artifacts) == 2:
        body = json.dumps(
            {
                "schema": "mandategraph.incorporation.v1",
                "worker_evidence": artifacts[0]["evidence_hex"],
                "subcontractor_evidence": artifacts[1]["evidence_hex"],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        incorporated = {
            "schema": "mandategraph.incorporation.v1",
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "worker_evidence": artifacts[0]["evidence_hex"],
            "subcontractor_evidence": artifacts[1]["evidence_hex"],
        }
    accepted = all(item["accepted"] for item in artifacts)
    public_artifacts = []
    for item in artifacts:
        copied = dict(item)
        copied.pop("canonical_json", None)
        public_artifacts.append(copied)
    return {
        "ok": accepted,
        "status": "verified-offline" if accepted else "rejected",
        "execution": "repository-inspection",
        "chain_submitted": False,
        "registry_checked": False,
        "enforced_by_mandate_contract": False,
        "voucher": {
            "status": "blocked",
            "reason": "No finalized mandate id is available, so no settlement voucher was constructed.",
        },
        "live_submission": {
            "status": "not-submitted",
            "reason": (
                "This path reads git objects and stops. It does not sign or broadcast. "
                "A new on-chain tree also needs a configured Concordium account."
            ),
        },
        "plan": planned,
        "artifacts": public_artifacts,
        "incorporation": incorporated,
        "reason": "accepted" if accepted else next(item["reason"] for item in artifacts if not item["accepted"]),
    }


def main() -> None:
    import sys

    raw = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
    objective = json.loads(raw) if raw.strip() else {}
    json.dump(run_commission(objective), sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
