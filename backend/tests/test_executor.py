import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.blockchain.executor import LiveExecutionGuardError, build_cli_command, execute_call
from app.blockchain.finality import FinalityReceipt, IntendedTransaction, extract_tx_hash
from app.blockchain.journal import ExecutionJournal
from app.deployment import DeploymentConfig


class ExecutorAndFinalityTests(unittest.TestCase):
    def _sample_call(self, *, authorized: bool = True, submitted: bool = False) -> dict:
        return {
            "entrypoint": "createRoot",
            "protocol_version": "v2",
            "role": "role:owner",
            "signer": "3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg",
            "amount": 100_000_000,
            "parameter": {
                "holder": "3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg",
                "scope": 3,
                "expires": "2027-01-01T00:00:00Z",
                "delegable": True,
                "evaluator": None,
                "claim_grace_ms": 60_000,
            },
            "authorized": authorized,
            "reason": "ok" if authorized else "blocked",
            "submitted": submitted,
        }

    def test_extract_tx_hash_parses_client_output(self):
        tx = "2316876cc05dbc8dadcaea852486f4af18c8ab381599ed6cab6f174eb5847bf0"
        out = f"Transaction '{tx}' sent to the baker.\nTransaction is finalized.\n"
        self.assertEqual(extract_tx_hash(out), tx)
        self.assertIsNone(extract_tx_hash("no hash here"))

    def test_execute_call_defaults_to_dry_run_without_submitting(self):
        call = self._sample_call()
        result = execute_call(
            call,
            contract_name="mandategraph_v2",
            schema_path=Path("/tmp/schema.bin"),
            execute=False,
        )
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["executed"])
        self.assertFalse(result["submitted"])
        self.assertFalse(result["finalized"])
        self.assertIn("--amount", result["command"])
        self.assertIn("100.000000", result["command"])
        self.assertIn("claim_grace_ms", result["parameter_json"])

    def test_execute_call_blocks_unauthorized_and_already_submitted(self):
        blocked = execute_call(
            self._sample_call(authorized=False),
            contract_name="mandategraph_v2",
            schema_path=Path("/tmp/schema.bin"),
            execute=True,
        )
        self.assertFalse(blocked["executed"])
        with self.assertRaises(RuntimeError):
            execute_call(
                self._sample_call(submitted=True),
                contract_name="mandategraph_v2",
                schema_path=Path("/tmp/schema.bin"),
                execute=True,
            )

    def _deployment(self, schema: Path) -> DeploymentConfig:
        return DeploymentConfig(
            network="testnet",
            network_id=2,
            endpoint="https://grpc.testnet.concordium.com:20000",
            contract_index=15000,
            contract_subindex=0,
            contract_name="mandategraph_v2",
            protocol_version="v2",
            module_ref="ab" * 32,
            schema_path=schema,
            deployment_block_height=51_500_000,
            deployment_block_hash="cd" * 32,
        )

    def test_live_execution_fails_closed_without_journal_or_intent(self):
        with tempfile.TemporaryDirectory() as tmp:
            schema = Path(tmp) / "schema.bin"
            schema.write_bytes(b"\x00")
            with self.assertRaises(LiveExecutionGuardError):
                execute_call(
                    self._sample_call(),
                    contract_name="mandategraph_v2",
                    schema_path=schema,
                    execute=True,
                )

    def test_execute_call_submits_and_verifies_grpc_finality(self):
        tx_hash = "ab" * 32
        seen_cmds = []

        def fake_runner(args):
            seen_cmds.append(args)
            return f"Transaction '{tx_hash}' sent to the baker.\n"

        sender = "3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg"

        def fake_verifier(tx):
            self.assertEqual(tx, tx_hash)
            return FinalityReceipt(
                tx_hash=tx_hash,
                finalized=True,
                block_hash="cd" * 32,
                block_height=51_500_000,
                ok=True,
                cost_micro_ccd=9_000_000,
                energy=1_100,
                reject_code=None,
                events=[{"kind": "created", "id": 1}],
                sender=sender,
                contract_index=15000,
                contract_subindex=0,
                entrypoint="createRoot",
                amount_micro_ccd=100_000_000,
                effect="contract_update",
            )

        with tempfile.TemporaryDirectory() as tmp:
            schema = Path(tmp) / "schema.bin"
            schema.write_bytes(b"\x00")
            journal = ExecutionJournal(Path(tmp) / "journal.sqlite")
            result = execute_call(
                self._sample_call(),
                contract_name="mandategraph_v2",
                schema_path=schema,
                execute=True,
                runner=fake_runner,
                verifier=fake_verifier,
                journal=journal,
                run_id="run",
                step_id="create_root",
                deployment=self._deployment(schema),
                intended=IntendedTransaction(
                    contract_index=15000,
                    contract_subindex=0,
                    entrypoint="createRoot",
                    sender=sender,
                    amount_micro_ccd=100_000_000,
                    module_ref="ab" * 32,
                    expected_effect="contract_update",
                    expected_event_kind="created",
                ),
            )
        self.assertTrue(result["executed"])
        self.assertTrue(result["submitted"])
        self.assertTrue(result["finalized"])
        self.assertEqual(result["tx_hash"], tx_hash)
        self.assertEqual(result["block_height"], 51_500_000)
        self.assertEqual(result["events"][0]["kind"], "created")
        self.assertEqual(len(seen_cmds), 1)
        self.assertIn("mandategraph_v2", seen_cmds[0])

    def test_registry_refusal_does_not_submit_or_claim_the_journal(self):
        previous = os.environ.get("MANDATEGRAPH_REQUIRE_REGISTRY")
        os.environ["MANDATEGRAPH_REQUIRE_REGISTRY"] = "1"
        calls = {"n": 0}

        def runner(_cmd):
            calls["n"] += 1
            return ""

        try:
            with tempfile.TemporaryDirectory() as tmp:
                schema = Path(tmp) / "schema.bin"
                schema.write_bytes(b"\x00")
                journal = ExecutionJournal(Path(tmp) / "journal.sqlite")
                with self.assertRaises(LiveExecutionGuardError):
                    execute_call(
                        self._sample_call(),
                        contract_name="mandategraph_v2",
                        schema_path=schema,
                        execute=True,
                        runner=runner,
                        journal=journal,
                        run_id="run",
                        step_id="create_root",
                        deployment=self._deployment(schema),
                        intended=IntendedTransaction(
                            contract_index=15000,
                            contract_subindex=0,
                            entrypoint="createRoot",
                            sender="3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg",
                            amount_micro_ccd=100_000_000,
                            module_ref="ab" * 32,
                            expected_effect="contract_update",
                            expected_event_kind="created",
                        ),
                        registry_transport=lambda _account: {"network": "testnet", "agents": []},
                    )
                self.assertEqual(journal.list_run("run"), [])
        finally:
            if previous is None:
                os.environ.pop("MANDATEGRAPH_REQUIRE_REGISTRY", None)
            else:
                os.environ["MANDATEGRAPH_REQUIRE_REGISTRY"] = previous
        self.assertEqual(calls["n"], 0)

    def test_build_cli_command_omits_amount_for_non_payable_calls(self):
        call = self._sample_call()
        call["entrypoint"] = "delegate"
        call["amount"] = 0
        cmd = build_cli_command(
            call,
            contract_name="mandategraph_v2",
            schema_path=Path("/tmp/schema.bin"),
            parameter_path=Path("/tmp/p.json"),
        )
        self.assertNotIn("--amount", cmd)


if __name__ == "__main__":
    unittest.main()
