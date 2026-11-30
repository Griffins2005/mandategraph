"""One research workflow on the reference ledger.

The ledger enforces budget, scope, and evaluator checks. This run does not
sign or submit a Concordium transaction.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import time as wall_clock

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mandategraph import Ledger, Rejected

from app.agents.analyst import write_analysis
from app.agents.data_provider import write_brief
from app.agents.evaluator import review
from app.agents.research import plan
from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH, ROLES
from app.blockchain.accounts import address_map, load_bindings
from app.blockchain.executor import prepare
from app.blockchain.transactions import as_bytes, signable_plan, voucher_plan
from app.evidence.artifacts import digest
from app.evidence.verification import matches
from app.identity.registry import lookup

MICRO = 1_000_000
STRANGER = "role:stranger"


def _step(actor: str, action: str, ok: bool, detail: str) -> dict:
    return {"actor": actor, "action": action, "ok": ok, "detail": detail}


def run(clock=None) -> dict:
    now = clock or (lambda: int(wall_clock()))
    expires = int(now()) + 30 * 24 * 60 * 60
    allowlist = frozenset(ROLES)
    ledger = Ledger(OWNER, EVALUATOR, allowlist, clock=now)
    steps = []

    root = ledger.create_root(OWNER, RESEARCH, ["read", "analyze"], 100 * MICRO, expires)
    steps.append(_step(OWNER, "commission", True, "Root mandate funded with 100 CCD for the research role."))

    jobs = plan()
    steps.append(
        _step(
            RESEARCH,
            "plan",
            True,
            "Reserved 25 CCD for a read and 35 CCD for analysis.",
        )
    )

    stranger = lookup(STRANGER, allowlist)
    steps.append(_step(RESEARCH, "verify counterparty", False, f"{STRANGER}: {stranger['reason']}."))

    mandates = {}
    for job in jobs:
        found = lookup(job["holder"], allowlist)
        steps.append(_step(RESEARCH, "verify counterparty", found["registered"], f"{job['holder']}: {found['reason']}."))
        if not found["registered"]:
            continue
        mandates[job["name"]] = ledger.delegate(
            RESEARCH,
            root,
            job["holder"],
            job["scope"],
            job["budget"],
            expires,
        )
        steps.append(
            _step(RESEARCH, "delegate", True, f"{job['name']} reserved {job['budget'] // MICRO} CCD for {job['holder']}.")
        )

    try:
        ledger.delegate(RESEARCH, root, DATA, ["read"], 50 * MICRO, expires)
        steps.append(_step(RESEARCH, "delegate", True, "Extra 50 CCD was reserved."))
    except Rejected as error:
        steps.append(_step(RESEARCH, "delegate", False, f"Extra 50 CCD rejected: {error}."))

    brief = write_brief()
    brief_hash = digest(brief)
    steps.append(_step(DATA, "execute", True, f"Data brief hashed to {brief_hash[:12]}."))

    analysis = write_analysis(brief_hash)
    analysis_hash = digest(analysis)
    steps.append(_step(ANALYST, "execute", True, f"Analysis hashed to {analysis_hash[:12]}."))

    accepted, reason = review(brief, analysis, jobs[0]["budget"], jobs[1]["budget"])
    steps.append(_step(EVALUATOR, "evaluate", accepted, reason))

    if accepted:
        for job, text, text_hash in ((jobs[0], brief, brief_hash), (jobs[1], analysis, analysis_hash)):
            receipt = digest(f"{job['name']}:{text_hash}")
            verified, reason = matches(job["name"], text, as_bytes(text_hash), as_bytes(receipt))
            steps.append(_step(EVALUATOR, "verify artifact", verified, reason))
            if not verified:
                continue
            ledger.settle(
                job["holder"],
                mandates[job["name"]],
                job["operation"],
                job["budget"],
                receipt,
                text_hash,
                EVALUATOR,
            )
            steps.append(
                _step(job["holder"], "settle", True, f"Paid {job['budget'] // MICRO} CCD against receipt {receipt[:12]}.")
            )
        ledger.revoke(OWNER, root)
        steps.append(_step(OWNER, "revoke", True, "Root revoked so the unused balance can be refunded."))
        for job in jobs:
            ledger.close(OWNER, mandates[job["name"]])
            steps.append(_step(OWNER, "close", True, f"Closed {job['name']}."))
        refunded = ledger.close(OWNER, root)
        steps.append(_step(OWNER, "close", True, f"Refunded {refunded // MICRO} CCD to the owner."))
    else:
        refunded = 0

    snapshot = ledger.snapshot()
    spent = sum(job["budget"] for job in jobs) if accepted else 0
    opened = datetime.fromtimestamp(int(now()), timezone.utc)
    expires_at = (opened + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = {
        "execution": "reference-ledger",
        "chain_submitted": False,
        "identity": "account allowlist, not CIS-8004",
        "accounts": list(ROLES),
        "steps": steps,
        "artifacts": [
            {"role": DATA, "hash": brief_hash, "text": brief},
            {"role": ANALYST, "hash": analysis_hash, "text": analysis},
        ],
        "spent": spent,
        "refunded": refunded,
        "mandates": snapshot["mandates"],
    }
    bindings = load_bindings()
    bound_map = address_map(bindings)
    report["bindings"] = bindings
    report["calls"] = prepare(signable_plan(report, expires_at, opened, bound_map, protocol_version="v2"))
    report["vouchers"] = voucher_plan(report, expires_at, bound_map, contract_version="v2")
    return report


def main() -> None:
    import json

    json.dump(run(), sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
