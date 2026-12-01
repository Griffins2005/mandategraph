#!/usr/bin/env python3
"""Security mutation-testing harness for `contracts/mandate/src/`.

Applies 8 critical single-site security mutations one at a time, compiles the
mutated Wasm contract and runs `cargo test --test invariants`, records whether
each mutant is KILLED (test suite fails) or SURVIVED (test suite passes), and
always restores the exact original source file in a `finally` block.

Usage:
    python3 audit/mutate_contract.py
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
CONTRACT_DIR = REPO / "contracts" / "mandate"


@dataclass(frozen=True)
class Mutation:
    mut_id: str
    name: str
    rel_path: str
    old: str
    new: str


MUTATIONS: list[Mutation] = [
    Mutation(
        mut_id="MUT-01",
        name="Weaken settlement available-balance guard (allow overspend)",
        rel_path="contracts/mandate/src/settlement.rs",
        old="    ensure!(\n        req.cost <= mandate.available()?,\n        ContractError::BudgetExceeded\n    );\n\n    with_mandate(host.state_mut(), req.id, |node| {\n        node.settled = node\n            .settled\n            .checked_add(req.cost)\n            .ok_or(ContractError::Overflow)?;\n        let committed = node\n            .settled\n            .checked_add(node.refunded)\n            .and_then(|v| v.checked_add(node.allocated))\n            .ok_or(ContractError::Overflow)?;\n        ensure!(committed <= node.budget, ContractError::BudgetExceeded);",
        new="    with_mandate(host.state_mut(), req.id, |node| {\n        node.settled = node\n            .settled\n            .checked_add(req.cost)\n            .ok_or(ContractError::Overflow)?;",
    ),
    Mutation(
        mut_id="MUT-02",
        name="Drop scope non-amplification guard in delegate",
        rel_path="contracts/mandate/src/delegation.rs",
        old="    ensure!(\n        scope_fits(params.scope, parent.mandate.scope),\n        ContractError::ScopeEscalation\n    );",
        new="    ensure!(params.scope != 0, ContractError::ScopeEscalation);",
    ),
    Mutation(
        mut_id="MUT-03",
        name="Allow orchestrator evaluator substitution in delegate",
        rel_path="contracts/mandate/src/delegation.rs",
        old="    let evaluator = match params.evaluator {\n        Some(ev) => {\n            ensure!(\n                ev.is_alias(&parent.mandate.evaluator),\n                ContractError::Unauthorized\n            );\n            parent.mandate.evaluator\n        }\n        None => parent.mandate.evaluator,\n    };",
        new="    let evaluator = params.evaluator.unwrap_or(parent.mandate.evaluator);",
    ),
    Mutation(
        mut_id="MUT-04",
        name="Raise MAX_OPEN_DESCENDANTS_PER_ROOT cap to 100_000 (AUD-01)",
        rel_path="contracts/mandate/src/mandate.rs",
        old="pub const MAX_OPEN_DESCENDANTS_PER_ROOT: u32 = 128;",
        new="pub const MAX_OPEN_DESCENDANTS_PER_ROOT: u32 = 100_000;",
    ),
    Mutation(
        mut_id="MUT-05",
        name="Disable Concordium 29-byte account alias canonicalization (AUD-02)",
        rel_path="contracts/mandate/src/mandate.rs",
        old="pub(crate) fn canonical_account(addr: AccountAddress) -> AccountAddress {\n    addr.get_alias(0).unwrap_or(addr)\n}",
        new="pub(crate) fn canonical_account(addr: AccountAddress) -> AccountAddress {\n    addr\n}",
    ),
    Mutation(
        mut_id="MUT-06",
        name="Disable cross-network voucher network_id check (AUD-04)",
        rel_path="contracts/mandate/src/settlement.rs",
        old="    ensure!(\n        voucher.network_id == host.state().network_id,\n        ContractError::InvalidVoucher\n    );",
        new="    ensure!(\n        voucher.network_id == voucher.network_id,\n        ContractError::InvalidVoucher\n    );",
    ),
    Mutation(
        mut_id="MUT-07",
        name="Flip grace-window boundary >= to > in settlement_ended (AUD-03)",
        rel_path="contracts/mandate/src/mandate.rs",
        old="        if now.millis >= grace_end {\n            return true;\n        }",
        new="        if now.millis > grace_end {\n            return true;\n        }",
    ),
    Mutation(
        mut_id="MUT-08",
        name="Disable voucher signature verification in settle_with_voucher",
        rel_path="contracts/mandate/src/settlement.rs",
        old="    ensure!(valid, ContractError::InvalidSignature);",
        new="    let _ = valid;",
    ),
]


def run_build_and_invariants() -> tuple[str, list[str]]:
    build = subprocess.run(
        ["cargo", "concordium", "build", "--out", "mandate.wasm.v1"],
        cwd=CONTRACT_DIR,
        capture_output=True,
        text=True,
    )
    if build.returncode != 0:
        return "build_error", [build.stderr.strip().splitlines()[-1] if build.stderr.strip() else "build failed"]
    test = subprocess.run(
        ["cargo", "test", "--test", "invariants"],
        cwd=CONTRACT_DIR,
        capture_output=True,
        text=True,
    )
    if test.returncode == 0:
        return "passed", []
    failed = re.findall(r"^test (\S+) \.\.\. FAILED$", test.stdout, re.MULTILINE)
    if not failed:
        return "compile_error", [test.stderr.strip().splitlines()[-1] if test.stderr.strip() else "test compile failed"]
    return "killed", failed


def main() -> int:
    t0 = time.monotonic()
    # Baseline check: unmutated contract + invariants suite MUST pass before running mutants!
    base_status, base_info = run_build_and_invariants()
    if base_status != "passed":
        print(f"ERROR: baseline unmutated test suite did not pass ({base_status}: {base_info})", file=sys.stderr)
        return 4

    killed = 0
    survived: list[str] = []

    for mut in MUTATIONS:
        target = REPO / mut.rel_path
        original = target.read_text(encoding="utf-8")
        count = original.count(mut.old)
        if count != 1:
            print(f"ERROR: {mut.mut_id} target snippet matched {count} times in {mut.rel_path}", file=sys.stderr)
            return 2

        mutated = original.replace(mut.old, mut.new, 1)
        mt0 = time.monotonic()
        try:
            target.write_text(mutated, encoding="utf-8")
            status, failed_tests = run_build_and_invariants()
        finally:
            target.write_text(original, encoding="utf-8")
        dt = time.monotonic() - mt0

        if status == "passed":
            survived.append(mut.mut_id)
            print(f"[SURVIVED] {mut.mut_id} ({dt:.1f}s) - {mut.name}", flush=True)
        elif status == "killed":
            killed += 1
            sample = ", ".join(failed_tests[:3])
            more = f" (+{len(failed_tests) - 3} more)" if len(failed_tests) > 3 else ""
            print(f"[KILLED]   {mut.mut_id} ({dt:.1f}s) - {mut.name} -> caught by: {sample}{more}", flush=True)
        else:
            print(f"[ERROR]    {mut.mut_id} ({dt:.1f}s) - {status}: {failed_tests}", file=sys.stderr)
            return 5

    # Rebuild clean unmutated Wasm artifact so mandate.wasm.v1 is guaranteed pristine.
    clean = subprocess.run(
        ["cargo", "concordium", "build", "--out", "mandate.wasm.v1"],
        cwd=CONTRACT_DIR,
        capture_output=True,
        text=True,
    )
    if clean.returncode != 0:
        print("ERROR: failed to rebuild clean Wasm after mutation run", file=sys.stderr)
        return 3

    total_dt = time.monotonic() - t0
    print(f"\nMUTATION SUMMARY: {killed}/{len(MUTATIONS)} killed ({100.0 * killed / len(MUTATIONS):.1f}%) in {total_dt:.1f}s")
    if survived:
        print(f"SURVIVED MUTANTS: {', '.join(survived)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
