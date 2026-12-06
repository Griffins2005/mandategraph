"""Finality and transaction-correspondence verification for Concordium transactions.

A simulation return is not a finalized id, and a finalized transaction hash alone
does not prove that the intended operation executed. `verify_finality()` queries
the Concordium node directly via `mandate-indexer locate` over TLS gRPC v2, and
`verify_correspondence()` independently asserts that the finalized transaction
matches the intended contract, entrypoint, canonical 29-byte sender, microCCD
amount, serialized parameter bytes, outcome, transfer recipient, and events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from app.blockchain.indexer import DEFAULT_ENDPOINT, _run_json
from app.parameters import same_concordium_account

RETURNED = re.compile(r"Return value:\s*(\d+)")
TX_HASH = re.compile(r"\b([0-9a-fA-F]{64})\b")


class TransactionPendingError(RuntimeError):
    """Transaction is known to the node (`received`/`committed`) but not yet finalized."""


class CorrespondenceError(ValueError):
    """Finalized on-chain transaction does not match the intended operation."""


@dataclass(frozen=True)
class FinalityReceipt:
    tx_hash: str
    finalized: bool
    block_hash: str
    block_height: int
    ok: bool
    cost_micro_ccd: int
    energy: int
    reject_code: int | None
    events: list[dict]
    status: str = "finalized"
    block_time: str = ""
    sender: str | None = None
    contract_index: int | None = None
    contract_subindex: int | None = None
    entrypoint: str | None = None
    amount_micro_ccd: int | None = None
    parameter_hex: str | None = None
    transfers: list[dict] = field(default_factory=list)
    effect: str | None = None
    module_ref: str | None = None


@dataclass(frozen=True)
class IntendedTransaction:
    contract_index: int
    contract_subindex: int
    entrypoint: str
    sender: str
    amount_micro_ccd: int = 0
    parameter_hex: str | None = None
    expect_ok: bool = True
    expected_reject_code: int | None = None
    expected_event_kind: str | None = None
    expected_event_fields: dict | None = None
    expected_transfer_to: str | None = None
    expected_transfer_amount: int | None = None
    network: str = "testnet"
    network_id: int = 2
    protocol_version: str = "v2"
    module_ref: str = ""
    expected_effect: str | None = None
    expected_module_ref: str | None = None


def returned_id(text: str) -> int | None:
    if "Invocation resulted in success" not in text and 'status "success"' not in text:
        return None
    match = RETURNED.search(text)
    if match is None:
        return None
    return int(match.group(1))


def extract_tx_hash(text: str) -> str | None:
    """Extract a 64-hex Concordium transaction hash from CLI submission output."""
    for line in text.splitlines():
        if "Transaction" in line or "hash" in line.lower():
            match = TX_HASH.search(line)
            if match:
                return match.group(1).lower()
    return None


def verify_finality(
    tx_hash: str,
    *,
    version: str = "v2",
    endpoint: str = DEFAULT_ENDPOINT,
    binary: Path | None = None,
) -> FinalityReceipt:
    """Verify transaction finality and extract full correspondence fields via `mandate-indexer locate`."""
    if not TX_HASH.fullmatch(tx_hash.strip()):
        raise ValueError(f"invalid transaction hash: {tx_hash!r}")
    data = _run_json(
        [
            "locate",
            "--tx",
            tx_hash.strip().lower(),
            "--version",
            version,
            "--endpoint",
            endpoint,
        ],
        binary=binary,
        timeout=60,
    )
    status = str(data.get("status", "finalized"))
    if status != "finalized":
        raise TransactionPendingError(
            f"transaction {tx_hash} has status {status!r} and is not yet finalized"
        )
    requested = tx_hash.strip().lower()
    returned = str(data.get("hash", "")).lower()
    if returned != requested:
        raise CorrespondenceError(
            f"node returned transaction {returned or '<missing>'} for requested transaction {requested}"
        )
    contract = data.get("contract") or {}
    amount_raw = data.get("amount_micro_ccd")
    return FinalityReceipt(
        tx_hash=returned,
        finalized=True,
        status=status,
        block_hash=str(data.get("block_hash") or ""),
        block_height=int(data["block_height"]),
        block_time=str(data.get("block_time") or ""),
        sender=data.get("sender"),
        contract_index=None if "index" not in contract else int(contract["index"]),
        contract_subindex=None if "subindex" not in contract else int(contract["subindex"]),
        entrypoint=data.get("entrypoint"),
        amount_micro_ccd=None if amount_raw is None else int(amount_raw),
        parameter_hex=data.get("parameter_hex"),
        ok=bool(data["ok"]),
        cost_micro_ccd=int(data["cost_micro_ccd"]),
        energy=int(data["energy"]),
        reject_code=data.get("reject_code"),
        transfers=list(data.get("transfers", [])),
        events=list(data.get("events", [])),
        effect=data.get("effect"),
        module_ref=data.get("module_ref"),
    )


def _field_matches(actual: object, expected: object) -> bool:
    if actual == expected:
        return True
    return str(actual) == str(expected)


def verify_correspondence(receipt: FinalityReceipt, intended: IntendedTransaction) -> None:
    """Assert that a finalized transaction matches the exact intended contract operation."""
    if not receipt.finalized or receipt.status != "finalized":
        raise CorrespondenceError(f"transaction {receipt.tx_hash} is not finalized (status={receipt.status!r})")
    if receipt.contract_index is None or receipt.contract_subindex is None:
        raise CorrespondenceError(f"transaction {receipt.tx_hash} is missing its contract address")
    if receipt.contract_index != intended.contract_index or receipt.contract_subindex != intended.contract_subindex:
        raise CorrespondenceError(
            f"contract mismatch: expected <{intended.contract_index},{intended.contract_subindex}>, "
            f"got <{receipt.contract_index},{receipt.contract_subindex}>"
        )
    if not receipt.entrypoint:
        raise CorrespondenceError(f"transaction {receipt.tx_hash} is missing its entrypoint")
    if receipt.entrypoint != intended.entrypoint:
        raise CorrespondenceError(
            f"entrypoint mismatch: expected {intended.entrypoint!r}, got {receipt.entrypoint!r}"
        )
    if receipt.sender is None:
        raise CorrespondenceError("finalized receipt missing sender address")
    # Match canonical 29-byte Concordium accounts when both are valid Base58Check, else exact string.
    if not (same_concordium_account(receipt.sender, intended.sender) or receipt.sender == intended.sender):
        raise CorrespondenceError(
            f"sender mismatch: expected {intended.sender!r}, got {receipt.sender!r}"
        )
    if receipt.ok != intended.expect_ok:
        raise CorrespondenceError(
            f"outcome mismatch: expected ok={intended.expect_ok}, got ok={receipt.ok} (reject_code={receipt.reject_code})"
        )
    if not intended.expect_ok and intended.expected_reject_code is not None:
        if receipt.reject_code != intended.expected_reject_code:
            raise CorrespondenceError(
                f"reject_code mismatch: expected {intended.expected_reject_code}, got {receipt.reject_code}"
            )
    if intended.expect_ok and receipt.amount_micro_ccd is None:
        raise CorrespondenceError(f"transaction {receipt.tx_hash} is missing its attached amount")
    if receipt.amount_micro_ccd is not None and int(receipt.amount_micro_ccd) != intended.amount_micro_ccd:
        raise CorrespondenceError(
            f"amount mismatch: expected {intended.amount_micro_ccd} microCCD, got {receipt.amount_micro_ccd}"
        )
    if intended.parameter_hex is not None:
        if not receipt.parameter_hex:
            raise CorrespondenceError(f"transaction {receipt.tx_hash} is missing serialized parameter bytes")
        if receipt.parameter_hex.lower() != intended.parameter_hex.lower():
            raise CorrespondenceError(
                f"parameter bytes mismatch: expected {intended.parameter_hex!r}, got {receipt.parameter_hex!r}"
            )
    if intended.expected_effect is not None and receipt.effect != intended.expected_effect:
        raise CorrespondenceError(
            f"effect mismatch: expected {intended.expected_effect!r}, got {receipt.effect!r}"
        )
    if intended.expected_module_ref is not None:
        if (receipt.module_ref or "").lower() != intended.expected_module_ref.lower():
            raise CorrespondenceError(
                f"module mismatch: expected {intended.expected_module_ref}, got {receipt.module_ref}"
            )
    if intended.expected_event_kind is not None:
        if not any(ev.get("kind") == intended.expected_event_kind for ev in receipt.events):
            raise CorrespondenceError(
                f"expected event kind {intended.expected_event_kind!r} not found in finalized events: {receipt.events}"
            )
    if intended.expected_event_fields:
        matched = False
        for ev in receipt.events:
            if intended.expected_event_kind is not None and ev.get("kind") != intended.expected_event_kind:
                continue
            if all(_field_matches(ev.get(key), value) for key, value in intended.expected_event_fields.items()):
                matched = True
                break
        if not matched:
            raise CorrespondenceError(
                f"expected event fields {intended.expected_event_fields!r} not found in {receipt.events}"
            )
    if intended.expected_transfer_to is not None:
        matched = False
        for tr in receipt.transfers:
            to_addr = str(tr.get("to", ""))
            amt = int(tr.get("amount_micro_ccd", 0))
            recipient_ok = same_concordium_account(to_addr, intended.expected_transfer_to) or (
                to_addr == intended.expected_transfer_to
            )
            amount_ok = (
                intended.expected_transfer_amount is None or amt == intended.expected_transfer_amount
            )
            if recipient_ok and amount_ok:
                matched = True
                break
        if not matched:
            raise CorrespondenceError(
                f"expected transfer to {intended.expected_transfer_to} "
                f"({intended.expected_transfer_amount} microCCD) not found in {receipt.transfers}"
            )


def extract_created_mandate_id(receipt: FinalityReceipt) -> int:
    """Extract the authoritative on-chain mandate ID from a finalized `Created` event."""
    if not receipt.finalized or not receipt.ok:
        raise CorrespondenceError("cannot extract mandate_id from an unfinalized or failed transaction")
    for ev in receipt.events:
        if ev.get("kind") == "created" and "id" in ev:
            return int(ev["id"])
    raise CorrespondenceError(f"no 'created' event found in finalized receipt {receipt.tx_hash}")
