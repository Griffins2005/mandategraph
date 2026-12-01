"""Minimal durable SQLite execution journal for crash recovery and idempotency.

Tracks every submitted blockchain operation by a stable `idempotency_key`
(`run_id:step_id`) with explicit uncertainty states:
- `PLANNED`: parameter hash persisted, not yet submitted.
- `SUBMITTING`: subprocess invoked; crash here leaves submission uncertain and
  MUST halt with `UncertainExecutionError` until resolved against chain state.
- `SUBMITTED_UNKNOWN`: tx_hash captured, awaiting finality verification. On
  restart, recovery queries `verify_finality(tx_hash)` rather than resubmitting.
- `FINALIZED_OK` / `FINALIZED_REJECTED`: finalized and correspondence-verified;
  subsequent restarts return the persisted record without submitting again.
- `FAILED_PRE_SUBMIT`: rejected locally before any network submission.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

STATUS_PLANNED = "PLANNED"
STATUS_SUBMITTING = "SUBMITTING"
STATUS_SUBMITTED_UNKNOWN = "SUBMITTED_UNKNOWN"
STATUS_FINALIZED_OK = "FINALIZED_OK"
STATUS_FINALIZED_REJECTED = "FINALIZED_REJECTED"
STATUS_FAILED_PRE_SUBMIT = "FAILED_PRE_SUBMIT"


class UncertainExecutionError(RuntimeError):
    """Raised when a previously initiated transaction has an unknown on-chain outcome."""


@dataclass(frozen=True)
class JournalRecord:
    idempotency_key: str
    run_id: str
    step_id: str
    entrypoint: str
    sender: str
    contract_index: int
    contract_subindex: int
    amount_micro_ccd: int
    parameter_sha256: str
    status: str
    tx_hash: str | None
    block_height: int | None
    block_hash: str | None
    mandate_id: int | None
    reject_code: int | None
    receipt: dict | None
    updated_at: str


def parameter_digest(param_json: str) -> str:
    return hashlib.sha256(param_json.encode("utf-8")).hexdigest()


class ExecutionJournal:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS executions (
                    idempotency_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    entrypoint TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    contract_index INTEGER NOT NULL,
                    contract_subindex INTEGER NOT NULL,
                    amount_micro_ccd INTEGER NOT NULL,
                    parameter_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL,
                    tx_hash TEXT,
                    block_height INTEGER,
                    block_hash TEXT,
                    mandate_id INTEGER,
                    reject_code INTEGER,
                    receipt_json TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> JournalRecord:
        raw_receipt = row["receipt_json"]
        return JournalRecord(
            idempotency_key=row["idempotency_key"],
            run_id=row["run_id"],
            step_id=row["step_id"],
            entrypoint=row["entrypoint"],
            sender=row["sender"],
            contract_index=int(row["contract_index"]),
            contract_subindex=int(row["contract_subindex"]),
            amount_micro_ccd=int(row["amount_micro_ccd"]),
            parameter_sha256=row["parameter_sha256"],
            status=row["status"],
            tx_hash=row["tx_hash"],
            block_height=row["block_height"],
            block_hash=row["block_hash"],
            mandate_id=row["mandate_id"],
            reject_code=row["reject_code"],
            receipt=json.loads(raw_receipt) if raw_receipt else None,
            updated_at=row["updated_at"],
        )

    def get(self, idempotency_key: str) -> JournalRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_run(self, run_id: str) -> list[JournalRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM executions WHERE run_id = ? ORDER BY rowid ASC",
                (run_id,),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def begin_submit(
        self,
        *,
        idempotency_key: str,
        run_id: str,
        step_id: str,
        entrypoint: str,
        sender: str,
        contract_index: int,
        contract_subindex: int,
        amount_micro_ccd: int,
        param_sha256: str,
    ) -> JournalRecord:
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO executions (
                    idempotency_key, run_id, step_id, entrypoint, sender,
                    contract_index, contract_subindex, amount_micro_ccd,
                    parameter_sha256, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    idempotency_key,
                    run_id,
                    step_id,
                    entrypoint,
                    sender,
                    contract_index,
                    contract_subindex,
                    amount_micro_ccd,
                    param_sha256,
                    STATUS_SUBMITTING,
                    now,
                ),
            )
        rec = self.get(idempotency_key)
        assert rec is not None
        return rec

    def record_submitted(self, idempotency_key: str, tx_hash: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE executions
                SET status = ?, tx_hash = ?, updated_at = ?
                WHERE idempotency_key = ?
                """,
                (STATUS_SUBMITTED_UNKNOWN, tx_hash.lower(), self._now(), idempotency_key),
            )

    def record_finalized(
        self,
        idempotency_key: str,
        *,
        ok: bool,
        tx_hash: str,
        block_height: int,
        block_hash: str,
        reject_code: int | None,
        mandate_id: int | None,
        receipt_dict: dict,
    ) -> None:
        status = STATUS_FINALIZED_OK if ok else STATUS_FINALIZED_REJECTED
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE executions
                SET status = ?, tx_hash = ?, block_height = ?, block_hash = ?,
                    reject_code = ?, mandate_id = ?, receipt_json = ?, updated_at = ?
                WHERE idempotency_key = ?
                """,
                (
                    status,
                    tx_hash.lower(),
                    block_height,
                    block_hash,
                    reject_code,
                    mandate_id,
                    json.dumps(receipt_dict),
                    self._now(),
                    idempotency_key,
                ),
            )

    def record_failed_pre_submit(self, idempotency_key: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE executions
                SET status = ?, updated_at = ?
                WHERE idempotency_key = ?
                """,
                (STATUS_FAILED_PRE_SUBMIT, self._now(), idempotency_key),
            )
