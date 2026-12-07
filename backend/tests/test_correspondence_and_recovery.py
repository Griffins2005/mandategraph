"""End-to-end correspondence, crash recovery, idempotency, deployment isolation,
single-path voucher, and real repository-audit worker/evaluator tests.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.orchestrator import run as run_ref_workflow
from app.agents.repo_audit_service import AuditTask, evaluate_deliverable, execute_worker_task
from app.blockchain.executor import execute_call
from app.blockchain.finality import (
    CorrespondenceError,
    FinalityReceipt,
    IntendedTransaction,
    TransactionPendingError,
    extract_created_mandate_id,
    verify_correspondence,
)
from app.blockchain.journal import (
    STATUS_FINALIZED_OK,
    STATUS_SUBMITTED_UNKNOWN,
    STATUS_SUBMITTING,
    ExecutionJournal,
    IntentConflictError,
    UncertainExecutionError,
)
from app.blockchain.transactions import voucher_plan, vouchers_from_snapshot
from app.blockchain.vouchers import (
    assert_executable_voucher,
    format_voucher_update_param,
    validate_account_signatures,
)
from app.chain import Snapshot
from app.deployment import (
    V1_DEPLOYMENT,
    DeploymentConfig,
    DeploymentMismatchError,
    load_deployment,
    verify_snapshot_matches_deployment,
)
from app.parameters import encode_concordium_account


def _acct(tag: int, alias: int = 0) -> str:
    return encode_concordium_account(bytes([tag]) + (b"\x33" * 28) + alias.to_bytes(3, "big"))


OWNER = _acct(1)
ORCH = _acct(2)
WORKER = _acct(3)
EVALUATOR = _acct(4)
REPO_ROOT = Path(__file__).resolve().parents[2]


class DeploymentConfigTests(unittest.TestCase):
    def test_v2_deployment_config_rejects_alias_collision_and_mainnet(self):
        base = {
            "network": "testnet",
            "network_id": 2,
            "endpoint": "https://grpc.testnet.concordium.com:20000",
            "contract": {"index": 15000, "subindex": 0, "name": "mandategraph_v2"},
            "protocol_version": "v2",
            "module_ref": "a" * 64,
            "schema_path": "contracts/mandate/.deploy-v2/schema.bin",
            "deployment_block": {"height": 52000000, "hash": "b" * 64},
            "roles": {
                "owner": OWNER,
                "orchestrator": ORCH,
                "worker": WORKER,
                "evaluator": EVALUATOR,
            },
        }
        cfg = DeploymentConfig.from_dict(base)
        self.assertEqual(cfg.contract_index, 15000)
        self.assertEqual(cfg.protocol_version, "v2")

        # Mainnet blocked by default.
        with self.assertRaises(ValueError):
            DeploymentConfig.from_dict({**base, "network": "mainnet", "network_id": 1})

        # Two roles sharing the same 29-byte Concordium account alias must fail!
        with self.assertRaises(ValueError):
            DeploymentConfig.from_dict(
                {**base, "roles": {**base["roles"], "evaluator": _acct(1, alias=42)}}
            )

    def test_manifest_stores_a_repo_relative_schema_path(self):
        cfg = DeploymentConfig.from_dict(
            {
                "network": "testnet",
                "network_id": 2,
                "endpoint": "https://grpc.testnet.concordium.com:20000",
                "contract": {"index": 13269, "subindex": 0, "name": "mandategraph_v2"},
                "protocol_version": "v2",
                "module_ref": "a" * 64,
                "schema_path": "contracts/mandate/.deploy-v2/schema.bin",
                "deployment_block": {"height": 51762740, "hash": "b" * 64},
                "roles": {
                    "owner": OWNER,
                    "orchestrator": ORCH,
                    "worker": WORKER,
                    "evaluator": EVALUATOR,
                },
            }
        )
        self.assertEqual(
            cfg.to_dict()["schema_path"],
            "contracts/mandate/.deploy-v2/schema.bin",
        )
        outside = cfg.to_dict()
        outside["schema_path"] = "/tmp/schema.bin"
        loaded = DeploymentConfig.from_dict(outside)
        self.assertEqual(str(loaded.to_dict()["schema_path"]), "/tmp/schema.bin")

    def test_snapshot_verification_blocks_v1_v2_and_module_mixing(self):
        v2_cfg = DeploymentConfig(
            network="testnet",
            network_id=2,
            endpoint="https://grpc.testnet.concordium.com:20000",
            contract_index=15000,
            contract_subindex=0,
            contract_name="mandategraph_v2",
            protocol_version="v2",
            module_ref="c" * 64,
            schema_path=REPO_ROOT / "contracts" / "mandate" / ".deploy" / "schema.bin",
            deployment_block_height=52000000,
        )
        # V1 on-chain snapshot against V2 deployment config must fail!
        with self.assertRaises(DeploymentMismatchError):
            verify_snapshot_matches_deployment({"version": "v1", "module": "c" * 64}, v2_cfg)
        # Wrong module reference must fail!
        with self.assertRaises(DeploymentMismatchError):
            verify_snapshot_matches_deployment({"version": "v2", "module": "d" * 64}, v2_cfg)
        # Wrong on-chain network_id must fail!
        with self.assertRaises(DeploymentMismatchError):
            verify_snapshot_matches_deployment(
                {"version": "v2", "module": "c" * 64, "totals": {"network_id": 1}},
                v2_cfg,
            )
        # Matching metadata succeeds.
        verify_snapshot_matches_deployment(
            {"version": "v2", "module": "c" * 64, "totals": {"network_id": 2}},
            v2_cfg,
        )
        with self.assertRaises(DeploymentMismatchError):
            verify_snapshot_matches_deployment({"version": "v2", "totals": {"network_id": 2}}, v2_cfg)
        with self.assertRaises(DeploymentMismatchError):
            verify_snapshot_matches_deployment({"version": "v2", "module": "c" * 64}, v2_cfg)
        with self.assertRaises(DeploymentMismatchError):
            verify_snapshot_matches_deployment(
                {
                    "version": "v2",
                    "module": "c" * 64,
                    "totals": {"network_id": 2},
                    "contract": {"index": 13175, "subindex": 0},
                },
                v2_cfg,
                require_complete=True,
            )
        self.assertEqual(load_deployment(env={}).contract_index, 13269)
        self.assertEqual(load_deployment(env={"MANDATEGRAPH_DEPLOYMENT": "v1"}).contract_index, V1_DEPLOYMENT.contract_index)


def _deployment(schema: Path, *, contract_index: int = 15000) -> DeploymentConfig:
    return DeploymentConfig(
        network="testnet",
        network_id=2,
        endpoint="https://grpc.testnet.concordium.com:20000",
        contract_index=contract_index,
        contract_subindex=0,
        contract_name="mandategraph_v2",
        protocol_version="v2",
        module_ref="ab" * 32,
        schema_path=schema,
        deployment_block_height=52_000_000,
        deployment_block_hash="cd" * 32,
    )


class CorrespondenceAndRecoveryTests(unittest.TestCase):
    def _valid_receipt(self, **overrides) -> FinalityReceipt:
        base = dict(
            tx_hash="1" * 64,
            finalized=True,
            status="finalized",
            block_hash="2" * 64,
            block_height=52000100,
            block_time="2026-12-01T12:00:00.123+00:00",
            sender=WORKER,
            contract_index=15000,
            contract_subindex=0,
            entrypoint="settleWithVoucher",
            amount_micro_ccd=0,
            parameter_hex="deadbeef",
            ok=True,
            cost_micro_ccd=12_000_000,
            energy=2100,
            reject_code=None,
            transfers=[{"from": {"index": 15000, "subindex": 0}, "to": WORKER, "amount_micro_ccd": "25000000"}],
            events=[{"kind": "settled", "id": 7, "cost": "25000000"}],
            effect="contract_update",
        )
        base.update(overrides)
        return FinalityReceipt(**base)

    def test_verify_correspondence_catches_every_mismatch(self):
        intended = IntendedTransaction(
            contract_index=15000,
            contract_subindex=0,
            entrypoint="settleWithVoucher",
            sender=WORKER,
            amount_micro_ccd=0,
            parameter_hex="deadbeef",
            expect_ok=True,
            expected_event_kind="settled",
            expected_event_fields={"cost": "25000000"},
            expected_transfer_to=WORKER,
            expected_transfer_amount=25_000_000,
            expected_effect="contract_update",
        )
        verify_correspondence(self._valid_receipt(), intended)
        # Canonical 29-byte Concordium alias of WORKER is accepted as the same sender & recipient.
        worker_alias = _acct(3, alias=777)
        verify_correspondence(
            self._valid_receipt(
                sender=worker_alias,
                transfers=[{"from": {"index": 15000, "subindex": 0}, "to": worker_alias, "amount_micro_ccd": "25000000"}],
            ),
            intended,
        )
        # Wrong contract, entrypoint, sender, amount, parameter, transfer recipient, or event kind must fail!
        for field, bad_val in [
            ("contract_index", 13175),
            ("entrypoint", "settle"),
            ("sender", ORCH),
            ("amount_micro_ccd", 1),
            ("parameter_hex", "cafebabe"),
            ("ok", False),
            ("events", [{"kind": "revoked"}]),
            ("transfers", [{"from": {"index": 15000, "subindex": 0}, "to": ORCH, "amount_micro_ccd": "25000000"}]),
            ("amount_micro_ccd", None),
            ("effect", "module_deployed"),
        ]:
            with self.assertRaises(CorrespondenceError, msg=f"expected mismatch for {field}"):
                verify_correspondence(self._valid_receipt(**{field: bad_val}), intended)

    def test_crash_after_submission_recovers_without_duplicate_payment(self):
        with tempfile.TemporaryDirectory() as tmp:
            schema = Path(tmp) / "schema.bin"
            schema.write_bytes(b"\x00")
            journal = ExecutionJournal(Path(tmp) / "journal.sqlite")
            call = {
                "entrypoint": "createRoot",
                "role": "owner",
                "signer": OWNER,
                "amount": 100_000_000,
                "parameter": {"holder": ORCH, "scope": 3, "expires": "2027-01-01T00:00:00Z", "delegable": True},
                "authorized": True,
                "reason": "authorized",
                "submitted": False,
            }
            intended = IntendedTransaction(
                contract_index=15000,
                contract_subindex=0,
                entrypoint="createRoot",
                sender=OWNER,
                amount_micro_ccd=100_000_000,
                expect_ok=True,
                expected_event_kind="created",
                module_ref="ab" * 32,
            )
            deployment = _deployment(schema)
            submit_count = {"n": 0}

            def runner(_cmd):
                submit_count["n"] += 1
                return f"Transaction {'9' * 64} successfully submitted.\n"

            def pending_verifier(_tx):
                raise TransactionPendingError("still in mempool")

            # First attempt submits tx, records SUBMITTED_UNKNOWN in SQLite, then interrupts while pending!
            with self.assertRaises(UncertainExecutionError):
                execute_call(
                    call,
                    contract_name="mandategraph_v2",
                    schema_path=schema,
                    execute=True,
                    runner=runner,
                    verifier=pending_verifier,
                    intended=intended,
                    journal=journal,
                    deployment=deployment,
                    run_id="run-1",
                    step_id="create_root",
                )
            self.assertEqual(submit_count["n"], 1)
            rec = journal.get("run-1:create_root")
            self.assertIsNotNone(rec)
            self.assertEqual(rec.status, STATUS_SUBMITTED_UNKNOWN)
            self.assertEqual(rec.tx_hash, "9" * 64)

            # Restart: node now reports finalized! Recovery MUST resolve without calling runner() again!
            finalized = FinalityReceipt(
                tx_hash="9" * 64,
                finalized=True,
                block_hash="a" * 64,
                block_height=52000105,
                block_time="2026-12-01T12:01:00Z",
                sender=OWNER,
                contract_index=15000,
                contract_subindex=0,
                entrypoint="createRoot",
                amount_micro_ccd=100_000_000,
                ok=True,
                cost_micro_ccd=9_000_000,
                energy=1500,
                reject_code=None,
                events=[{"kind": "created", "id": 11}],
                effect="contract_update",
            )
            res = execute_call(
                call,
                contract_name="mandategraph_v2",
                schema_path=schema,
                execute=True,
                runner=runner,
                verifier=lambda _tx: finalized,
                intended=intended,
                journal=journal,
                deployment=deployment,
                run_id="run-1",
                step_id="create_root",
            )
            self.assertEqual(submit_count["n"], 1)  # ZERO duplicate submission!
            self.assertTrue(res["recovered"])
            self.assertEqual(res["mandate_id"], 11)
            self.assertEqual(extract_created_mandate_id(finalized), 11)
            self.assertEqual(journal.get("run-1:create_root").status, STATUS_FINALIZED_OK)

            # Third call (already finalized) also returns persisted result without touching runner or verifier!
            res2 = execute_call(
                call,
                contract_name="mandategraph_v2",
                schema_path=schema,
                execute=True,
                runner=lambda _c: self.fail("must not resubmit"),
                verifier=lambda _t: self.fail("must not re-verify finalized step"),
                intended=intended,
                journal=journal,
                deployment=deployment,
                run_id="run-1",
                step_id="create_root",
            )
            self.assertTrue(res2["recovered"])
            self.assertEqual(res2["mandate_id"], 11)

            larger = dict(call)
            larger["amount"] = 1_000_000_000
            with self.assertRaises(IntentConflictError):
                execute_call(
                    larger,
                    contract_name="mandategraph_v2",
                    schema_path=schema,
                    execute=True,
                    runner=lambda _c: self.fail("must not submit a different amount"),
                    verifier=lambda _t: self.fail("must not accept a different amount"),
                    intended=IntendedTransaction(
                        contract_index=15000,
                        contract_subindex=0,
                        entrypoint="createRoot",
                        sender=OWNER,
                        amount_micro_ccd=1_000_000_000,
                        module_ref="ab" * 32,
                    ),
                    journal=journal,
                    deployment=deployment,
                    run_id="run-1",
                    step_id="create_root",
                )
            self.assertEqual(submit_count["n"], 1)

    def test_crash_mid_submission_before_tx_hash_halts_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            schema = Path(tmp) / "schema.bin"
            schema.write_bytes(b"\x00")
            journal = ExecutionJournal(Path(tmp) / "journal.sqlite")
            call = {
                "entrypoint": "settleWithVoucher",
                "role": "worker",
                "signer": WORKER,
                "amount": 0,
                "parameter": {"voucher": {}, "signatures": {}},
                "authorized": True,
                "reason": "authorized",
                "submitted": False,
            }
            intended = IntendedTransaction(
                contract_index=15000,
                contract_subindex=0,
                entrypoint="settleWithVoucher",
                sender=WORKER,
                amount_micro_ccd=0,
                module_ref="ab" * 32,
            )
            deployment = _deployment(schema)
            # Simulate crash right after the submission claim, before a tx hash was returned.
            with self.assertRaises(UncertainExecutionError):
                execute_call(
                    call,
                    contract_name="mandategraph_v2",
                    schema_path=schema,
                    execute=True,
                    runner=lambda _c: "connection reset by peer",
                    journal=journal,
                    deployment=deployment,
                    intended=intended,
                    run_id="run-crash",
                    step_id="voucher_redeem",
                )
            self.assertEqual(journal.get("run-crash:voucher_redeem").status, STATUS_SUBMITTING)
            # Restart MUST refuse to blindly re-submit!
            with self.assertRaises(UncertainExecutionError):
                execute_call(
                    call,
                    contract_name="mandategraph_v2",
                    schema_path=schema,
                    execute=True,
                    runner=lambda _c: self.fail("must NEVER resubmit uncertain tx"),
                    journal=journal,
                    deployment=deployment,
                    intended=intended,
                    run_id="run-crash",
                    step_id="voucher_redeem",
                )


class SinglePathVoucherAndRepoAuditServiceTests(unittest.TestCase):
    def test_simulated_voucher_plan_is_never_executable(self):
        report = run_ref_workflow(clock=lambda: 1_700_000_000)
        # Even if caller passes a concrete contract_index, voucher_plan uses simulated IDs and MUST NOT be executable!
        previews = voucher_plan(report, "2027-01-01T00:00:00.250Z", contract_index=15000)
        for item in previews:
            self.assertTrue(item["preview_only"])
            self.assertFalse(item["executable"])
            self.assertEqual(item["mandate_id_source"], "simulated_fixture")
            with self.assertRaises(ValueError):
                assert_executable_voucher(item)

    def test_real_repo_audit_service_and_executable_voucher_formatting(self):
        task = AuditTask(
            task_id="audit-contract-src",
            target_dir=REPO_ROOT / "contracts" / "mandate" / "src",
            glob_patterns=("*.rs",),
            max_unsafe_occurrences=0,
        )
        deliverable = execute_worker_task(task, mandate_id=42)
        self.assertGreaterEqual(deliverable.report["file_count"], 5)
        self.assertEqual(deliverable.report["unsafe_hits"], 0)
        self.assertIsNotNone(deliverable.report["locked_packages"])

        ok, reason = evaluate_deliverable(
            task,
            mandate_id=42,
            canonical_json=deliverable.canonical_json,
            claimed_evidence_hex=deliverable.evidence_hex,
            claimed_receipt_hex=deliverable.receipt_hex,
        )
        self.assertTrue(ok, reason)

        # Tampering with a single file digest inside the JSON must be rejected by independent disk inspection!
        tampered_obj = json.loads(deliverable.canonical_json)
        tampered_obj["files"][0]["sha256"] = "0" * 64
        tampered_json = json.dumps(tampered_obj, sort_keys=True, separators=(",", ":"))
        import hashlib

        tampered_ev = hashlib.sha256(tampered_json.encode()).hexdigest()
        tampered_rcpt = hashlib.sha256(f"mandate:42:{task.task_id}:{tampered_ev}".encode()).hexdigest()
        ok_bad, reason_bad = evaluate_deliverable(
            task,
            mandate_id=42,
            canonical_json=tampered_json,
            claimed_evidence_hex=tampered_ev,
            claimed_receipt_hex=tampered_rcpt,
        )
        self.assertFalse(ok_bad)
        self.assertIn("contradict", reason_bad)

        # Construct executable voucher from finalized v2 gRPC snapshot with millisecond deadline!
        snap = Snapshot(
            balance=60_000_000,
            block="f" * 64,
            version="v2",
            source="grpc-v2-indexer",
            contract_index=15000,
            contract_subindex=0,
            totals={"network_id": 2},
            mandates=[
                {
                    "id": 42,
                    "parent": 41,
                    "issuer": ORCH,
                    "holder": WORKER,
                    "evaluator": EVALUATOR,
                    "scope": 1,
                    "budget": 60_000_000,
                    "spent": 0,
                    "refunded": 0,
                    "allocated": 0,
                    "available": 60_000_000,
                    "expires": "2027-01-01T00:00:00Z",
                    "delegable": False,
                    "revoked": False,
                    "closed": False,
                }
            ],
        )
        vouchers = vouchers_from_snapshot(
            snap,
            [
                {
                    "mandate_id": 42,
                    "operation": 1,
                    "cost": 25_000_000,
                    "receipt_hex": deliverable.receipt_hex,
                    "evidence_hex": deliverable.evidence_hex,
                }
            ],
            "2026-12-31T23:59:59.456Z",
        )
        self.assertEqual(len(vouchers), 1)
        req = vouchers[0]
        self.assertTrue(req["executable"])
        self.assertEqual(req["mandate_id_source"], "finalized_onchain_state")
        assert_executable_voucher(req)

        # Validate AccountSignatures schema and format exact settleWithVoucher parameter.
        sigs = {"0": {"0": "ab" * 64}}
        param = format_voucher_update_param(req, sigs)
        self.assertEqual(param["voucher"]["mandate_id"], 42)
        self.assertEqual(param["voucher"]["claim_deadline"], "2026-12-31T23:59:59.456Z")
        self.assertEqual(param["signatures"], [[0, [[0, {"Ed25519": ["ab" * 64]}]]]])

        # Malformed signature length must be rejected.
        with self.assertRaises(ValueError):
            validate_account_signatures({"0": {"0": "abcd"}})


if __name__ == "__main__":
    unittest.main()
