"""Durable SQLite journal for exactly-once economic execution.

An idempotency key names one economic operation. Ownership of submission is a
single atomic transition into `SUBMITTING`. A second process that observes the
same key must recover the existing transaction, return the finalized receipt,
or stop with `UncertainExecutionError`. It must not submit again.

The idempotency digest is the complete economic intent, not the parameter JSON
alone:

    I = SHA-256(network, contract, module, protocol, entrypoint,
                canonical sender, attached microCCD, parameter bytes)

Nonce and transaction expiry are attempt identity. They are not part of `I`.
Finalized rows cannot be moved back to `SUBMITTING`.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import struct

from app.parameters import canonical_account_id

STATUS_PLANNED = "PLANNED"
STATUS_SUBMITTING = "SUBMITTING"
STATUS_SUBMITTED_UNKNOWN = "SUBMITTED_UNKNOWN"
STATUS_FINALIZED_OK = "FINALIZED_OK"
STATUS_FINALIZED_REJECTED = "FINALIZED_REJECTED"
STATUS_FAILED_PRE_SUBMIT = "FAILED_PRE_SUBMIT"

_FINAL = {STATUS_FINALIZED_OK, STATUS_FINALIZED_REJECTED}

# Legal mutations of durable execution state. Re-reading a finalized row is not
# a mutation and is not listed here.
_TRANSITIONS: dict[str | None, set[str]] = {
    None: {STATUS_SUBMITTING},
    STATUS_PLANNED: {STATUS_SUBMITTING},
    STATUS_FAILED_PRE_SUBMIT: {STATUS_SUBMITTING},
    STATUS_SUBMITTING: {STATUS_SUBMITTED_UNKNOWN, STATUS_FAILED_PRE_SUBMIT},
    STATUS_SUBMITTED_UNKNOWN: {STATUS_FINALIZED_OK, STATUS_FINALIZED_REJECTED},
    STATUS_FINALIZED_OK: set(),
    STATUS_FINALIZED_REJECTED: set(),
}

_ALTERS = (
    ("intent_sha256", "TEXT NOT NULL DEFAULT ''"),
    ("network", "TEXT NOT NULL DEFAULT ''"),
    ("network_id", "INTEGER NOT NULL DEFAULT -1"),
    ("protocol_version", "TEXT NOT NULL DEFAULT ''"),
    ("module_ref", "TEXT NOT NULL DEFAULT ''"),
    ("claim_token", "TEXT"),
    ("identity_json", "TEXT NOT NULL DEFAULT ''"),
)


class UncertainExecutionError(RuntimeError):
    """A transaction was started and its on-chain outcome is not yet known."""


class IntentConflictError(ValueError):
    """The same idempotency key was reused for a different economic intent."""


class StaleJournalError(RuntimeError):
    """A process tried to mutate a journal row it does not own."""


def transition_allowed(previous: str | None, new: str) -> bool:
    """Return whether `previous -> new` is a legal journal mutation."""
    return new in _TRANSITIONS.get(previous, set())


def canonical_parameter_bytes(parameter: object) -> bytes:
    """Canonical UTF-8 JSON for a contract parameter value.

    Object key order is not part of the identity. This is the parameter the
    executor hands to the schema encoder; live execution replaces it with the
    schema-serialized chain bytes when those bytes are available.
    """
    return json.dumps(parameter, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def parameter_digest(parameter_bytes: bytes) -> str:
    return hashlib.sha256(parameter_bytes).hexdigest()


def _u64(value: int, name: str) -> int:
    if type(value) is not int or value < 0 or value >= (1 << 64):
        raise ValueError(f"{name} must be an unsigned 64-bit integer")
    return value


def _prefixed(payload: bytes) -> bytes:
    if len(payload) >= (1 << 32):
        raise ValueError("intent field exceeds 4 GiB")
    return struct.pack("<I", len(payload)) + payload


@dataclass(frozen=True)
class EconomicIntent:
    """Immutable identity of one contract operation, independent of nonce."""

    network: str
    network_id: int
    protocol_version: str
    module_ref: str
    contract_index: int
    contract_subindex: int
    entrypoint: str
    sender: str
    amount_micro_ccd: int
    parameter_bytes: bytes

    def canonical_bytes(self) -> bytes:
        module = bytes.fromhex(self.module_ref) if self.module_ref else b""
        if self.module_ref and len(module) != 32:
            raise ValueError("module_ref must be empty or 32 bytes")
        sender_id = canonical_account_id(self.sender)
        if sender_id is None:
            sender = b"\x00" + self.sender.encode("utf-8")
        else:
            sender = b"\x01" + sender_id
        return b"".join(
            (
                b"mg-intent-v1",
                struct.pack("<Q", _u64(self.network_id, "network_id")),
                _prefixed(self.network.encode("utf-8")),
                _prefixed(self.protocol_version.encode("utf-8")),
                _prefixed(module),
                struct.pack(
                    "<QQ",
                    _u64(self.contract_index, "contract_index"),
                    _u64(self.contract_subindex, "contract_subindex"),
                ),
                _prefixed(self.entrypoint.encode("utf-8")),
                _prefixed(sender),
                struct.pack("<Q", _u64(self.amount_micro_ccd, "amount_micro_ccd")),
                _prefixed(self.parameter_bytes),
            )
        )

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()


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
    intent_sha256: str = ""
    network: str = ""
    network_id: int = -1
    protocol_version: str = ""
    module_ref: str = ""
    claim_token: str | None = None
    identity_json: str = ""


@dataclass(frozen=True)
class SubmissionClaim:
    """Result of one atomic attempt to own submission of an intent."""

    acquired: bool
    token: str | None
    record: JournalRecord


class ExecutionJournal:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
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
                    updated_at TEXT NOT NULL,
                    intent_sha256 TEXT NOT NULL DEFAULT '',
                    network TEXT NOT NULL DEFAULT '',
                    network_id INTEGER NOT NULL DEFAULT -1,
                    protocol_version TEXT NOT NULL DEFAULT '',
                    module_ref TEXT NOT NULL DEFAULT '',
                    claim_token TEXT
                )
                """
            )
            existing = {row[1] for row in conn.execute("PRAGMA table_info(executions)")}
            for name, declaration in _ALTERS:
                if name not in existing:
                    conn.execute(f"ALTER TABLE executions ADD COLUMN {name} {declaration}")
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    @contextmanager
    def _immediate(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> JournalRecord:
        keys = set(row.keys())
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
            intent_sha256=row["intent_sha256"] if "intent_sha256" in keys else "",
            network=row["network"] if "network" in keys else "",
            network_id=int(row["network_id"]) if "network_id" in keys else -1,
            protocol_version=row["protocol_version"] if "protocol_version" in keys else "",
            module_ref=row["module_ref"] if "module_ref" in keys else "",
            claim_token=row["claim_token"] if "claim_token" in keys else None,
            identity_json=row["identity_json"] if "identity_json" in keys else "",
        )

    def get(self, idempotency_key: str) -> JournalRecord | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        finally:
            conn.close()
        return self._row_to_record(row) if row is not None else None

    def list_run(self, run_id: str) -> list[JournalRecord]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM executions WHERE run_id = ? ORDER BY rowid ASC",
                (run_id,),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_record(row) for row in rows]

    def _require_same_intent(self, row: sqlite3.Row, intent: EconomicIntent) -> None:
        digest = intent.digest()
        stored = row["intent_sha256"] or ""
        if stored != digest:
            raise IntentConflictError(
                f"idempotency key {row['idempotency_key']} is already bound to intent "
                f"{stored[:12] or '<legacy>'}, not {digest[:12]}"
            )

    def claim_submission(
        self,
        intent: EconomicIntent,
        *,
        idempotency_key: str,
        run_id: str,
        step_id: str,
    ) -> SubmissionClaim:
        """Atomically take exclusive ownership of submission, or observe the current row.

        The check and the insert happen in one `BEGIN IMMEDIATE` transaction.
        A finalized or in-flight row is never rewritten to `SUBMITTING`.
        """
        digest = intent.digest()
        token = secrets.token_hex(16)
        now = self._now()
        param_sha = parameter_digest(intent.parameter_bytes)
        with self._immediate() as conn:
            row = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                if not transition_allowed(None, STATUS_SUBMITTING):
                    raise StaleJournalError("illegal transition into SUBMITTING")
                conn.execute(
                    """
                    INSERT INTO executions (
                        idempotency_key, run_id, step_id, entrypoint, sender,
                        contract_index, contract_subindex, amount_micro_ccd,
                        parameter_sha256, status, updated_at, intent_sha256,
                        network, network_id, protocol_version, module_ref, claim_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        idempotency_key,
                        run_id,
                        step_id,
                        intent.entrypoint,
                        intent.sender,
                        intent.contract_index,
                        intent.contract_subindex,
                        intent.amount_micro_ccd,
                        param_sha,
                        STATUS_SUBMITTING,
                        now,
                        digest,
                        intent.network,
                        intent.network_id,
                        intent.protocol_version,
                        intent.module_ref.lower(),
                        token,
                    ),
                )
                acquired = True
            else:
                self._require_same_intent(row, intent)
                status = row["status"]
                if status in (STATUS_FAILED_PRE_SUBMIT, STATUS_PLANNED):
                    if not transition_allowed(status, STATUS_SUBMITTING):
                        raise StaleJournalError(f"illegal transition {status} -> SUBMITTING")
                    updated = conn.execute(
                        """
                        UPDATE executions
                        SET status = ?, claim_token = ?, updated_at = ?
                        WHERE idempotency_key = ? AND status = ? AND intent_sha256 = ?
                              AND tx_hash IS NULL
                        """,
                        (STATUS_SUBMITTING, token, now, idempotency_key, status, digest),
                    )
                    acquired = updated.rowcount == 1
                else:
                    acquired = False
                    token = None
            stored = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        assert stored is not None
        record = self._row_to_record(stored)
        if not acquired:
            token = None
        return SubmissionClaim(acquired=acquired, token=token, record=record)

    def attach_identity(self, idempotency_key: str, payload: dict, *, claim_token: str) -> None:
        """Store the registry decision on the row that owns this submission, before broadcast."""
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        with self._immediate() as conn:
            updated = conn.execute(
                """
                UPDATE executions
                SET identity_json = ?, updated_at = ?
                WHERE idempotency_key = ? AND status = ? AND claim_token = ? AND tx_hash IS NULL
                """,
                (encoded, self._now(), idempotency_key, STATUS_SUBMITTING, claim_token),
            )
            if updated.rowcount != 1:
                raise StaleJournalError(f"{idempotency_key} cannot store an identity decision")

    def record_submitted(self, idempotency_key: str, tx_hash: str, *, claim_token: str) -> None:
        """Move `SUBMITTING` to `SUBMITTED_UNKNOWN` for the owning claim only."""
        tx = tx_hash.lower()
        if len(tx) != 64 or any(ch not in "0123456789abcdef" for ch in tx):
            raise ValueError(f"invalid transaction hash: {tx_hash!r}")
        with self._immediate() as conn:
            row = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is None or not transition_allowed(row["status"], STATUS_SUBMITTED_UNKNOWN):
                raise StaleJournalError(f"{idempotency_key} cannot accept a transaction hash")
            if row["claim_token"] != claim_token or row["tx_hash"] is not None:
                raise StaleJournalError(f"{idempotency_key} submission is owned by another claim")
            updated = conn.execute(
                """
                UPDATE executions
                SET status = ?, tx_hash = ?, updated_at = ?
                WHERE idempotency_key = ? AND status = ? AND claim_token = ? AND tx_hash IS NULL
                """,
                (
                    STATUS_SUBMITTED_UNKNOWN,
                    tx,
                    self._now(),
                    idempotency_key,
                    STATUS_SUBMITTING,
                    claim_token,
                ),
            )
            if updated.rowcount != 1:
                raise StaleJournalError(f"{idempotency_key} lost submission ownership")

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
        intent_sha256: str,
    ) -> None:
        """Record finality once. A second writer of the same transaction is a no-op."""
        status = STATUS_FINALIZED_OK if ok else STATUS_FINALIZED_REJECTED
        tx = tx_hash.lower()
        with self._immediate() as conn:
            row = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                raise StaleJournalError(f"{idempotency_key} does not exist")
            if (row["intent_sha256"] or "") != intent_sha256:
                raise IntentConflictError(f"{idempotency_key} intent does not match the finalized receipt")
            if row["status"] in _FINAL:
                if row["status"] == status and (row["tx_hash"] or "").lower() == tx:
                    return
                raise StaleJournalError(f"finalized journal row {idempotency_key} cannot be overwritten")
            if row["status"] != STATUS_SUBMITTED_UNKNOWN or (row["tx_hash"] or "").lower() != tx:
                raise StaleJournalError(f"{idempotency_key} is not the submitted transaction {tx}")
            if not transition_allowed(row["status"], status):
                raise StaleJournalError(f"illegal transition {row['status']} -> {status}")
            updated = conn.execute(
                """
                UPDATE executions
                SET status = ?, tx_hash = ?, block_height = ?, block_hash = ?,
                    reject_code = ?, mandate_id = ?, receipt_json = ?, updated_at = ?
                WHERE idempotency_key = ? AND status = ? AND tx_hash = ? AND intent_sha256 = ?
                """,
                (
                    status,
                    tx,
                    block_height,
                    block_hash,
                    reject_code,
                    mandate_id,
                    json.dumps(receipt_dict),
                    self._now(),
                    idempotency_key,
                    STATUS_SUBMITTED_UNKNOWN,
                    tx,
                    intent_sha256,
                ),
            )
            if updated.rowcount != 1:
                raise StaleJournalError(f"{idempotency_key} finality update lost the race")

    def record_failed_pre_submit(self, idempotency_key: str, *, claim_token: str) -> None:
        """Mark a claim that failed before any transaction was broadcast."""
        with self._immediate() as conn:
            row = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is None or not transition_allowed(row["status"], STATUS_FAILED_PRE_SUBMIT):
                raise StaleJournalError(f"{idempotency_key} cannot be marked failed before submission")
            if row["claim_token"] != claim_token or row["tx_hash"] is not None:
                raise StaleJournalError(f"{idempotency_key} is no longer an unsent claim")
            updated = conn.execute(
                """
                UPDATE executions
                SET status = ?, updated_at = ?
                WHERE idempotency_key = ? AND status = ? AND claim_token = ? AND tx_hash IS NULL
                """,
                (
                    STATUS_FAILED_PRE_SUBMIT,
                    self._now(),
                    idempotency_key,
                    STATUS_SUBMITTING,
                    claim_token,
                ),
            )
            if updated.rowcount != 1:
                raise StaleJournalError(f"{idempotency_key} pre-submit failure lost ownership")
