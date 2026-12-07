"""Read agents and receipts from finalized transaction status.

The contract stores the allowlist and used receipts, and it has no view that
returns either set. A successful registerAgent or settle transaction is the
record those previews can check.
"""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

from app.chain import extract_json
from app.deployment import TRANSACTIONS, V2_CONTRACT, V2_SETTLEMENT, load_deployment
from app.report import transaction_text

REJECT_CODE = re.compile(r"failed with code (-?\d+)")
ENTRYPOINT = re.compile(r"mandate\.([A-Za-z]+)")
FAILED_ENTRYPOINT = re.compile(r"'([A-Za-z]+)' in 'mandate'")
REGISTERED = re.compile(
    r"""mandate\.registerAgent"' with parameter:\s*'"([1-9A-HJ-NP-Za-km-z]+)"'"""
)
COST = re.compile(r"and cost ([0-9]+(?:\.[0-9]+)?) CCD")


@dataclass(frozen=True)
class Authority:
    agents: frozenset[str]
    receipts: frozenset[tuple[int, ...]]
    cached: bool = False


def parse_status(text: str) -> dict:
    named = ENTRYPOINT.search(text)
    failed = FAILED_ENTRYPOINT.search(text)
    code = REJECT_CODE.search(text)
    entrypoint = named.group(1) if named else failed.group(1) if failed else None
    registered = REGISTERED.search(text)
    receipt = None
    if entrypoint == "settle" and 'status "success"' in text:
        parameter = extract_json(text)
        values = parameter.get("receipt") if isinstance(parameter, dict) else None
        if isinstance(values, list) and len(values) == 32:
            receipt = tuple(int(value) for value in values)
    return {
        "success": 'status "success"' in text,
        "rejected": 'status "rejected"' in text,
        "code": int(code.group(1)) if code else None,
        "entrypoint": entrypoint,
        "agent": registered.group(1) if registered else None,
        "receipt": receipt,
    }


def authority_from(statuses: list[str]) -> Authority:
    agents: set[str] = set()
    receipts: set[tuple[int, ...]] = set()
    for text in statuses:
        parsed = parse_status(text)
        if not parsed["success"]:
            continue
        if parsed["agent"]:
            agents.add(parsed["agent"])
        if parsed["receipt"] is not None:
            receipts.add(parsed["receipt"])
    return Authority(frozenset(agents), frozenset(receipts))


def chain_cost(text: str) -> str | None:
    match = COST.search(text)
    if match is None:
        return None
    return f"{match.group(1)} CCD"


def _history_row(tx: dict, text: str) -> dict:
    parsed = parse_status(text)
    cost = chain_cost(text)
    recorded = {
        "ok": tx["ok"],
        "kind": tx["kind"],
        "hash": tx["hash"],
        "summary": tx["summary"],
        "detail": tx["detail"],
    }
    matches = cost is not None and (parsed["success"] or parsed["rejected"]) and parsed["success"] == tx["ok"]
    if not matches:
        recorded["ok"] = False
        recorded["detail"] = "status did not match the recorded transaction"
        return recorded
    detail = cost
    if parsed["rejected"] and parsed["code"] is not None:
        detail = f"code {parsed['code']} · {cost}"
    recorded["ok"] = parsed["success"]
    recorded["detail"] = detail
    return recorded


def verified_history(fetch=None) -> list[dict]:
    fetcher = fetch or transaction_text

    def read(tx: dict) -> str:
        try:
            return fetcher(tx["hash"])
        except Exception as error:
            return f"unavailable: {error}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        texts = list(pool.map(read, TRANSACTIONS))
    return [_history_row(tx, text) for tx, text in zip(TRANSACTIONS, texts)]


def overspend_blocked(text: str) -> bool:
    """The recorded v1 `<13175, 0>` overspend. v2 `BudgetExceeded` is code `-18`."""
    parsed = parse_status(text)
    return parsed["rejected"] and parsed["entrypoint"] == "delegate" and parsed["code"] == -15


_cached: Authority | None = None
_cached_at = 0.0


def recorded_v2_authority() -> Authority:
    """Agents and the voucher receipt from the recorded `<13269, 0>` transactions.

    This does not query the node and does not use the v1 history.
    """
    cfg = load_deployment()
    agents = frozenset(cfg.roles[name] for name in ("orchestrator", "worker"))
    receipt = tuple(bytes.fromhex(V2_SETTLEMENT["receipt"]))
    return Authority(agents, frozenset({receipt}))


def load_authority(fetch=None) -> Authority:
    global _cached, _cached_at
    if fetch is None and load_deployment().contract_index == V2_CONTRACT["index"]:
        return recorded_v2_authority()
    fetcher = fetch or transaction_text
    if fetch is None and _cached is not None and time.time() - _cached_at < 20:
        return replace(_cached, cached=True)
    statuses = []
    for tx in TRANSACTIONS:
        if tx["ok"] and tx["kind"] in {"registerAgent", "settle"}:
            statuses.append(fetcher(tx["hash"]))
    found = authority_from(statuses)
    if not found.agents or not found.receipts:
        raise ValueError("finalized transactions did not include an agent and a receipt")
    if fetch is None:
        _cached = found
        _cached_at = time.time()
    return found
