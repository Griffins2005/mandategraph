"""Check that one execution's artifact, voucher, and payment name the same work.

A valid artifact from another execution does not satisfy this check.
"""

from __future__ import annotations

from app.parameters import same_concordium_account


def _hex_bytes(value: object) -> str | None:
    if isinstance(value, str):
        text = value.strip().lower()
        if len(text) == 64 and all(ch in "0123456789abcdef" for ch in text):
            return text
        return None
    if isinstance(value, list) and len(value) == 32 and all(isinstance(item, int) and 0 <= item <= 255 for item in value):
        return bytes(value).hex()
    return None


def _accounts_match(left: object, right: object) -> bool:
    if same_concordium_account(left, right):
        return True
    return isinstance(left, str) and isinstance(right, str) and left != "" and left == right


def verify_execution_record(record: dict) -> dict:
    """Return whether the artifact, voucher evidence, holder, and payment are one execution."""
    mismatches: list[str] = []
    artifact = _hex_bytes(record.get("artifact_sha256"))
    voucher = _hex_bytes(record.get("voucher_evidence"))
    event = _hex_bytes(record.get("settlement_evidence"))
    if artifact is None or voucher is None or event is None:
        mismatches.append("artifact, voucher, and settlement evidence must be 32-byte digests")
    elif not (artifact == voucher == event):
        mismatches.append("artifact digest, voucher evidence, and settlement event evidence differ")

    wallet = record.get("execution_wallet")
    holder = record.get("mandate_holder")
    recipient = record.get("payment_recipient")
    if not wallet or not holder or not recipient:
        mismatches.append("execution wallet, mandate holder, and payment recipient are required")
    elif not (_accounts_match(wallet, holder) and _accounts_match(holder, recipient)):
        mismatches.append("execution wallet, mandate holder, and payment recipient are not the same account")

    settlement_tx = str(record.get("settlement_tx") or "")
    voucher_tx = str(record.get("voucher_tx") or settlement_tx)
    if settlement_tx and voucher_tx and settlement_tx != voucher_tx:
        mismatches.append("voucher transaction and settlement transaction differ")
    mandate_id = record.get("mandate_id")
    if not isinstance(mandate_id, int) or isinstance(mandate_id, bool) or mandate_id < 1:
        mismatches.append("mandate id must be the finalized mandate identifier")
    return {
        "ok": not mismatches,
        "mismatches": mismatches,
        "artifact_sha256": artifact,
        "voucher_evidence": voucher,
        "settlement_evidence": event,
    }
