"""Bind a workflow role to a Concordium account.

Addresses come from the environment or from backend/accounts.local.json.
That file is not committed. An empty or invalid value leaves the role unbound.
"""

import json
import os
from pathlib import Path

from app.agents.roles import ANALYST, DATA, EVALUATOR, OWNER, RESEARCH
from app.parameters import account_address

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
