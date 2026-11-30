"""Read a mandate id from a successful contract result.

A simulation return is not a finalized id. Callers keep it separate from
state that came from a submitted transaction.
"""

import re

RETURNED = re.compile(r"Return value:\s*(\d+)")


def returned_id(text: str) -> int | None:
    if "Invocation resulted in success" not in text and 'status "success"' not in text:
        return None
    match = RETURNED.search(text)
    if match is None:
        return None
    return int(match.group(1))
