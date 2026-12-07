"""The execution story a judge can check.

The chain half is the recorded `<13269, 0>` settlement. The task half is a git
audit of the committed contract sources. Those digests are different, and the
historical voucher was not checked against CIS-8004.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.agents.repo_audit_service import AuditTask, evaluate_deliverable, execute_worker_task
from app.chain import recorded_v2_snapshot
from app.deployment import REPO, V2_DEPLOYMENT, V2_SETTLEMENT, V2_TRANSACTIONS
from app.policy import closed_workflow, invariants


def _tx(prefix: str) -> dict:
    row = next(item for item in V2_TRANSACTIONS if item["hash"].startswith(prefix))
    return {"ok": row["ok"], "hash": row["hash"], "summary": row["summary"], "detail": row["detail"]}


def _head(repo: Path) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or "git rev-parse HEAD failed")
    return completed.stdout.strip()


def execution_story(repo: Path | None = None) -> dict:
    root = repo or REPO
    commit = _head(root)
    task = AuditTask(
        task_id="mandate-contract-sources",
        target_dir=root / "contracts" / "mandate" / "src",
        glob_patterns=("*.rs",),
        max_unsafe_occurrences=0,
        commit=commit,
    )
    try:
        delivered = execute_worker_task(task, mandate_id=0)
        accepted, reason = evaluate_deliverable(
            task,
            mandate_id=0,
            canonical_json=delivered.canonical_json,
            claimed_evidence_hex=delivered.evidence_hex,
            claimed_receipt_hex=delivered.receipt_hex,
        )
        reference = {
            "ok": accepted,
            "reason": reason,
            "commit": delivered.report["commit"],
            "file_count": delivered.report["file_count"],
            "total_bytes": delivered.report["total_bytes"],
            "unsafe_hits": delivered.report["unsafe_hits"],
            "evidence_hex": delivered.evidence_hex,
            "receipt_hex": delivered.receipt_hex,
        }
    except (OSError, ValueError, RuntimeError) as error:
        reference = {"ok": False, "reason": str(error), "commit": commit, "evidence_hex": "", "receipt_hex": ""}

    snapshot = recorded_v2_snapshot("MANDATEGRAPH_SNAPSHOT=recorded")
    checks = [*invariants(snapshot), *closed_workflow(snapshot)]
    on_chain_evidence = V2_SETTLEMENT["evidence"]
    historical_path = root / "evidence" / "v2" / "historical-artifact.json"
    if historical_path.is_file():
        historical_artifact = json.loads(historical_path.read_text(encoding="utf-8"))
    else:
        historical_artifact = {
            "matches_voucher_evidence": False,
            "note": "The original deliverable bytes were not in this checkout.",
        }
    return {
        "chain_submitted_by_this_report": False,
        "registry_checked_during_settlement": False,
        "live_delegation_depth": 1,
        "deeper_delegation": "Covered by the contract tests and the model checker. Not the tree that ran on <13269, 0>.",
        "contract": {"index": 13269, "subindex": 0},
        "roles": dict(V2_DEPLOYMENT.roles),
        "steps": [
            {"n": 1, "name": "Commission", **_tx("e0e4f231")},
            {"n": 2, "name": "Delegate to the worker", **_tx("c25d4c12")},
            {
                "n": 3,
                "name": "Identity",
                "ok": True,
                "hash": "",
                "summary": "Orchestrator and worker were registered accounts",
                "detail": "CIS-8004 was not checked. The four accounts came from one identity.",
            },
            {"n": 4, "name": "Voucher settlement", **_tx("5c5a9f61")},
            {"n": 5, "name": "Overspend rejected", **_tx("c738d852")},
            {"n": 6, "name": "Evaluator substitution rejected", **_tx("4c23d84a")},
            {"n": 7, "name": "Voucher replay rejected", **_tx("39f675eb")},
            {"n": 8, "name": "Premature close rejected", **_tx("2c95ac0b")},
            {"n": 9, "name": "Refund", **_tx("e953c477")},
        ],
        "settlement": {
            "hash": V2_SETTLEMENT["hash"],
            "cost_micro_ccd": V2_SETTLEMENT["cost"],
            "fee_micro_ccd": V2_SETTLEMENT["fee_micro_ccd"],
            "paid_to": V2_SETTLEMENT["paid_to"],
            "evaluator": V2_SETTLEMENT["evaluator"],
            "receipt": V2_SETTLEMENT["receipt"],
            "evidence": on_chain_evidence,
            "via_voucher": True,
        },
        "historical_artifact": historical_artifact,
        "reference_task": {
            **reference,
            "on_chain_evidence": on_chain_evidence,
            "matches_on_chain_evidence": reference.get("evidence_hex") == on_chain_evidence,
            "note": (
                "The evaluator re-read git objects at the commissioned commit. "
                "This digest is not the evidence hash settled on <13269, 0>."
            ),
        },
        "reconciliation": {
            "ok": all(check["ok"] for check in checks),
            "funded_micro_ccd": 100_000_000,
            "settled_micro_ccd": 25_000_000,
            "refunded_micro_ccd": 75_000_000,
            "balance_micro_ccd": 0,
            "technical_reclaim": "The contract returned the unspent 75 CCD. The balance is 0.",
            "economic_reclaim": (
                "The worker paid a 23.540263 CCD transaction fee to receive 25 CCD. "
                "About 1.46 CCD of that payment remained after the fee. "
                "Returning the unspent budget does not refund that fee."
            ),
        },
    }


def main() -> None:
    import json
    import sys

    json.dump(execution_story(), sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
