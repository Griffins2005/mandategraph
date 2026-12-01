"""Bounds a Concordium parameter has to satisfy before a preview can allow it.

Includes exact Concordium Base58Check decoding (version 0x01 + 32-byte account +
4-byte SHA256d checksum) and 29-byte canonical alias comparison so the 2^24
aliases of a single Concordium account are detected as the same account.
"""

from datetime import datetime, timezone
import hashlib
import re

ACCOUNT = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{50}$")
_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {ch: idx for idx, ch in enumerate(_B58_ALPHABET)}
CANONICAL_ACCOUNT_BYTES = 29


def _b58decode(text: str) -> bytes | None:
    if not text:
        return None
    num = 0
    for ch in text:
        digit = _B58_INDEX.get(ch)
        if digit is None:
            return None
        num = num * 58 + digit
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big") if num else b""
    leading_zeros = len(text) - len(text.lstrip("1"))
    return (b"\x00" * leading_zeros) + raw


def encode_concordium_account(raw32: bytes) -> str:
    """Encode a 32-byte Concordium account address into canonical Base58Check."""
    if not isinstance(raw32, (bytes, bytearray)) or len(raw32) != 32:
        raise ValueError("Concordium account must be 32 bytes")
    payload = b"\x01" + bytes(raw32)
    checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    data = payload + checksum
    num = int.from_bytes(data, "big")
    chars = []
    while num > 0:
        num, rem = divmod(num, 58)
        chars.append(_B58_ALPHABET[rem])
    leading_zeros = len(data) - len(data.lstrip(b"\x00"))
    return ("1" * leading_zeros) + "".join(reversed(chars))


def decode_concordium_account(value: object) -> bytes | None:
    """Verify Base58Check + version byte 0x01 and return the 32-byte account address."""
    if not isinstance(value, str) or not ACCOUNT.fullmatch(value):
        return None
    decoded = _b58decode(value)
    if decoded is None or len(decoded) != 37:
        return None
    payload, checksum = decoded[:33], decoded[33:]
    if payload[0] != 0x01:
        return None
    expected = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    if checksum != expected:
        return None
    return payload[1:]


def canonical_account_id(value: object) -> bytes | None:
    """Return the 29-byte canonical Concordium account identity (ignoring 3-byte alias)."""
    raw = decode_concordium_account(value)
    return raw[:CANONICAL_ACCOUNT_BYTES] if raw is not None else None


def same_concordium_account(a: object, b: object) -> bool:
    """True iff `a` and `b` are valid Concordium addresses aliasing the same account."""
    ca, cb = canonical_account_id(a), canonical_account_id(b)
    return ca is not None and cb is not None and ca == cb


def account_address(value: object) -> bool:
    """True iff `value` is a syntactically and checksum-valid Concordium account address."""
    return decode_concordium_account(value) is not None


def valid_receipt(receipt: tuple[int, ...] | list[int]) -> bool:
    values = tuple(receipt)
    return (
        len(values) == 32
        and all(isinstance(byte, int) and not isinstance(byte, bool) and 0 <= byte <= 255 for byte in values)
        and any(byte != 0 for byte in values)
    )


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)
