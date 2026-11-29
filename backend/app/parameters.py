"""Bounds a Concordium parameter has to satisfy before a preview can allow it."""

import re
from datetime import datetime, timezone

ACCOUNT = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{50}$")


def account_address(value: object) -> bool:
    return isinstance(value, str) and ACCOUNT.fullmatch(value) is not None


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
