"""Concurrent submission ownership, intent conflicts, and git-pinned artifacts."""

import fcntl
import json
import multiprocessing
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.repo_audit_service import AuditTask, evaluate_deliverable, execute_worker_task
from app.blockchain.executor import execute_call
from app.blockchain.finality import FinalityReceipt, IntendedTransaction
from app.blockchain.journal import (
    STATUS_FINALIZED_OK,
    STATUS_SUBMITTING,
    EconomicIntent,
    ExecutionJournal,
    IntentConflictError,
    StaleJournalError,
    UncertainExecutionError,
    transition_allowed,
)
from app.blockchain.transactions import vouchers_from_snapshot
from app.chain import Snapshot
from app.deployment import DeploymentConfig
from app.parameters import encode_concordium_account


def _acct(tag: int) -> str:
    return encode_concordium_account(bytes([tag]) + (b"\x44" * 28) + b"\x00\x00\x00")


OWNER = _acct(1)
MODULE = "ab" * 32


def _intent(**overrides) -> EconomicIntent:
    base = dict(
        network="testnet",
        network_id=2,
        protocol_version="v2",
        module_ref=MODULE,
        contract_index=15000,
        contract_subindex=0,
        entrypoint="createRoot",
        sender=OWNER,
        amount_micro_ccd=100_000_000,
        parameter_bytes=b'{"holder":"a"}',
    )
    base.update(overrides)
    return EconomicIntent(**base)


def _deployment(schema: Path) -> DeploymentConfig:
    return DeploymentConfig(
        network="testnet",
        network_id=2,
        endpoint="https://grpc.testnet.concordium.com:20000",
        contract_index=15000,
        contract_subindex=0,
        contract_name="mandategraph_v2",
        protocol_version="v2",
        module_ref=MODULE,
        schema_path=schema,
        deployment_block_height=52_000_000,
        deployment_block_hash="cd" * 32,
    )


def _race_worker(db: str, directory: str, name: str, schema: str) -> None:
    root = Path(directory)
    seen = root / f"seen-{name}"
    out = root / f"out-{name}"
    journal = ExecutionJournal(db)
    if journal.get("race:create") is not None:
        out.write_text("preexisting")
        return
    seen.write_text("absent")
    while not (root / "go").exists():
        time.sleep(0.01)

    def runner(_cmd):
        counter = root / "counter"
        with counter.open("r+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            current = int(handle.read() or "0")
            handle.seek(0)
            handle.write(str(current + 1))
            handle.truncate()
        time.sleep(0.3)
        return "Transaction " + ("ab" * 32) + " sent to the baker.\n"

    def verifier(_tx):
        return FinalityReceipt(
            tx_hash="ab" * 32,
            finalized=True,
            block_hash="cd" * 32,
            block_height=52_000_100,
            ok=True,
            cost_micro_ccd=1,
            energy=1,
            reject_code=None,
            events=[{"kind": "created", "id": 1}],
            sender=OWNER,
            contract_index=15000,
            contract_subindex=0,
            entrypoint="createRoot",
            amount_micro_ccd=100_000_000,
            effect="contract_update",
        )

    call = {
        "entrypoint": "createRoot",
        "signer": OWNER,
        "amount": 100_000_000,
        "parameter": {"holder": OWNER},
        "authorized": True,
        "reason": "authorized",
        "submitted": False,
    }
    try:
        execute_call(
            call,
            contract_name="mandategraph_v2",
            schema_path=Path(schema),
            execute=True,
            runner=runner,
            verifier=verifier,
            intended=IntendedTransaction(
                contract_index=15000,
                contract_subindex=0,
                entrypoint="createRoot",
                sender=OWNER,
                amount_micro_ccd=100_000_000,
                module_ref=MODULE,
                expected_effect="contract_update",
            ),
            journal=journal,
            deployment=_deployment(Path(schema)),
            run_id="race",
            step_id="create",
        )
        out.write_text("done")
    except UncertainExecutionError:
        out.write_text("uncertain")
    except Exception as exc:
        out.write_text(f"error:{type(exc).__name__}:{exc}")


class JournalOwnershipTests(unittest.TestCase):
    def test_transitions_and_stale_finalized_rows(self):
        self.assertTrue(transition_allowed(None, STATUS_SUBMITTING))
        self.assertFalse(transition_allowed(STATUS_FINALIZED_OK, STATUS_SUBMITTING))
        self.assertFalse(transition_allowed("SUBMITTED_UNKNOWN", STATUS_SUBMITTING))
        with tempfile.TemporaryDirectory() as tmp:
            journal = ExecutionJournal(Path(tmp) / "journal.sqlite")
            claim = journal.claim_submission(
                _intent(),
                idempotency_key="run:root",
                run_id="run",
                step_id="root",
            )
            self.assertTrue(claim.acquired)
            second = journal.claim_submission(
                _intent(),
                idempotency_key="run:root",
                run_id="run",
                step_id="root",
            )
            self.assertFalse(second.acquired)
            journal.record_submitted("run:root", "ab" * 32, claim_token=claim.token)
            with self.assertRaises(StaleJournalError):
                journal.record_submitted("run:root", "cd" * 32, claim_token=claim.token)
            journal.record_finalized(
                "run:root",
                ok=True,
                tx_hash="ab" * 32,
                block_height=1,
                block_hash="cd" * 32,
                reject_code=None,
                mandate_id=1,
                receipt_dict={"ok": True},
                intent_sha256=_intent().digest(),
            )
            self.assertEqual(journal.get("run:root").status, STATUS_FINALIZED_OK)
            with self.assertRaises(StaleJournalError):
                journal.record_finalized(
                    "run:root",
                    ok=True,
                    tx_hash="11" * 32,
                    block_height=2,
                    block_hash="ee" * 32,
                    reject_code=None,
                    mandate_id=2,
                    receipt_dict={"ok": False},
                    intent_sha256=_intent().digest(),
                )
            with self.assertRaises(IntentConflictError):
                journal.claim_submission(
                    _intent(amount_micro_ccd=1_000_000_000),
                    idempotency_key="run:root",
                    run_id="run",
                    step_id="root",
                )
            with self.assertRaises(IntentConflictError):
                journal.claim_submission(
                    _intent(sender=_acct(9)),
                    idempotency_key="run:root",
                    run_id="run",
                    step_id="root",
                )
            with self.assertRaises(IntentConflictError):
                journal.claim_submission(
                    _intent(contract_index=9, entrypoint="delegate"),
                    idempotency_key="run:root",
                    run_id="run",
                    step_id="root",
                )

    def test_two_processes_observe_absence_and_only_one_submits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "journal.sqlite"
            schema = root / "schema.bin"
            schema.write_bytes(b"\x00")
            ExecutionJournal(db)
            (root / "counter").write_text("0")
            context = multiprocessing.get_context("fork")
            processes = [
                context.Process(target=_race_worker, args=(str(db), tmp, name, str(schema)))
                for name in ("a", "b")
            ]
            for process in processes:
                process.start()
            deadline = time.time() + 5
            while time.time() < deadline:
                if (root / "seen-a").exists() and (root / "seen-b").exists():
                    break
                time.sleep(0.01)
            else:
                self.fail("both processes did not observe an absent idempotency key")
            (root / "go").write_text("go")
            for process in processes:
                process.join(10)
                self.assertEqual(process.exitcode, 0)
            self.assertEqual(int((root / "counter").read_text()), 1)
            self.assertEqual(ExecutionJournal(db).get("race:create").tx_hash, "ab" * 32)
            outcomes = {(root / "out-a").read_text(), (root / "out-b").read_text()}
            self.assertTrue(outcomes <= {"done", "uncertain"}, outcomes)


class VoucherProvenanceTests(unittest.TestCase):
    def test_snapshot_contract_cannot_be_overridden_and_metadata_is_required(self):
        mandate = {
            "id": 7,
            "parent": None,
            "issuer": OWNER,
            "holder": _acct(2),
            "evaluator": _acct(3),
            "scope": 1,
            "budget": 25_000_000,
            "spent": 0,
            "allocated": 0,
            "available": 25_000_000,
            "expires": "2027-01-01T00:00:00Z",
            "delegable": False,
            "revoked": False,
            "closed": False,
        }
        snapshot = Snapshot(
            balance=25_000_000,
            block="aa" * 32,
            version="v2",
            source="grpc-v2-indexer",
            contract_index=15000,
            module=MODULE,
            totals={"network_id": 2},
            mandates=[mandate],
        )
        with self.assertRaises(ValueError):
            vouchers_from_snapshot(
                snapshot,
                [{
                    "mandate_id": 7,
                    "operation": 1,
                    "cost": 1_000,
                    "receipt_hex": "11" * 32,
                    "evidence_hex": "22" * 32,
                }],
                "2026-12-01T00:00:00Z",
                contract_index=14001,
            )
        bare = Snapshot(
            balance=1,
            block="aa" * 32,
            version="v2",
            source="grpc-v2-indexer",
            contract_index=15000,
            module="",
            totals=None,
            mandates=[mandate],
        )
        with self.assertRaises(ValueError):
            vouchers_from_snapshot(bare, [], "2026-12-01T00:00:00Z")


class GitPinnedAuditTests(unittest.TestCase):
    def test_worktree_edits_do_not_change_the_pinned_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.check_call(["git", "init"], cwd=repo, stdout=subprocess.DEVNULL)
            subprocess.check_call(["git", "config", "user.email", "audit@example.com"], cwd=repo)
            subprocess.check_call(["git", "config", "user.name", "audit"], cwd=repo)
            (repo / "lib.rs").write_text("fn audited() {}\n")
            subprocess.check_call(["git", "add", "lib.rs"], cwd=repo)
            subprocess.check_call(["git", "commit", "-m", "pin"], cwd=repo, stdout=subprocess.DEVNULL)
            commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
            task = AuditTask(task_id="pin", target_dir=repo, commit=commit, glob_patterns=("*.rs",))
            deliverable = execute_worker_task(task, mandate_id=3)
            (repo / "lib.rs").write_text("fn audited() { let tampered = 1; }\n")
            ok, reason = evaluate_deliverable(
                task,
                mandate_id=3,
                canonical_json=deliverable.canonical_json,
                claimed_evidence_hex=deliverable.evidence_hex,
                claimed_receipt_hex=deliverable.receipt_hex,
            )
            self.assertTrue(ok, reason)
            claimed = json.loads(deliverable.canonical_json)
            claimed["files"][0]["sha256"] = "0" * 64
            tampered = json.dumps(claimed, sort_keys=True, separators=(",", ":"))
            import hashlib

            evidence = hashlib.sha256(tampered.encode()).hexdigest()
            receipt = hashlib.sha256(f"mandate:3:{task.task_id}:{evidence}".encode()).hexdigest()
            ok, reason = evaluate_deliverable(
                task,
                mandate_id=3,
                canonical_json=tampered,
                claimed_evidence_hex=evidence,
                claimed_receipt_hex=receipt,
            )
            self.assertFalse(ok)
            self.assertIn("contradict", reason)


if __name__ == "__main__":
    unittest.main()
