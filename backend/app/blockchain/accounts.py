"""Bind a workflow role to a Concordium account.

Addresses come from the environment or from backend/accounts.local.json.
That file is not committed. An empty or invalid value leaves the role unbound.
"""

import json
import os
from pathlib import Path

from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH
from app.parameters import account_address, canonical_account_id

ROLE_KEYS = {
    "owner": OWNER,
    "research": RESEARCH,
    "data": DATA,
    "analyst": ANALYST,
    "evaluator": EVALUATOR,
}
LOCAL = Path(__file__).resolve().parents[2] / "accounts.local.json"


def load_bindings(path: Path | None = None, env: dict | None = None) -> list[dict]:
    source = path if path is not None else LOCAL
    file_values: dict = {}
    if source.is_file():
        text = source.read_text().strip()
        if text:
            try:
                loaded = json.loads(text)
            except json.JSONDecodeError:
                loaded = {}
            if isinstance(loaded, dict):
                file_values = loaded
    environment = os.environ if env is None else env
    rows = []
    for key, role in ROLE_KEYS.items():
        raw = environment.get(f"MANDATEGRAPH_ACCOUNT_{key.upper()}", "")
        if raw == "":
            candidate = file_values.get(key, "")
            raw = candidate if isinstance(candidate, str) else ""
        address = raw if account_address(raw) else None
        rows.append({"role": key, "id": role, "address": address, "bound": address is not None})
    return rows


def address_map(rows: list[dict]) -> dict[str, str]:
    return {row["id"]: row["address"] for row in rows if row["address"]}


def alias_collisions(rows: list[dict]) -> list[tuple[str, str]]:
    """Return pairs of bound roles whose addresses alias the same 29-byte Concordium account."""
    seen: dict[bytes, str] = {}
    collisions: list[tuple[str, str]] = []
    for row in rows:
        addr = row.get("address")
        if not addr:
            continue
        cid = canonical_account_id(addr)
        if cid is None:
            continue
        if cid in seen:
            collisions.append((seen[cid], row["role"]))
        else:
            seen[cid] = row["role"]
    return collisions
