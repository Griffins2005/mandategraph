"""Bind a settlement to the artifact the evaluator accepted.

The contract stores the evidence hash and rejects only 32 zero bytes. It does
not recompute the artifact. The evaluator has to pass this check before the
settle call is treated as ready to sign.
"""

from app.evidence.artifacts import digest


def matches(name: str, text: str, evidence: list[int] | tuple[int, ...], receipt: list[int] | tuple[int, ...]) -> tuple[bool, str]:
    if len(evidence) != 32 or len(receipt) != 32:
        return False, "evidence does not match the artifact"
    actual = bytes.fromhex(digest(text))
    if bytes(evidence) != actual:
        return False, "evidence does not match the artifact"
    expected = bytes.fromhex(digest(f"{name}:{actual.hex()}"))
    if bytes(receipt) != expected:
        return False, "receipt does not match the artifact"
    return True, "artifact matches the settlement evidence"
