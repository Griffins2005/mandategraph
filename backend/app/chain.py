import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from pathlib import Path

from app.deployment import (
    CONTRACT,
    V2_CONTRACT,
    V2_SETTLEMENT,
    DeploymentConfig,
    explorer_contract_url,
    DeploymentMismatchError,
    load_deployment,
    recorded_receipts,
    verify_snapshot_matches_deployment,
)

REPO = Path(__file__).resolve().parents[2]
SCHEMA = REPO / "contracts" / "mandate" / ".deploy" / "schema.bin"
GRPC = [
    "--grpc-ip",
    "grpc.testnet.concordium.com",
    "--grpc-port",
    "20000",
    "--secure",
]
ANSI = re.compile(r"\x1b\[[0-9;]*m")
BLOCK_HASH = re.compile(r"^[0-9a-fA-F]{64}$")
MAX_MANDATES = 256


@dataclass(frozen=True)
class Snapshot:
    balance: int
    mandates: list[dict]
    block: str = ""
    cached: bool = False
    version: str = "v1"
    source: str = "concordium-client"
    contract_index: int = CONTRACT["index"]
    contract_subindex: int = CONTRACT["subindex"]
    module: str = CONTRACT["module"]
    totals: dict | None = None
    note: str = ""


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text)


def extract_json(text: str) -> dict | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start : index + 1])
    return None


def finalized_block(text: str) -> str:
    for line in strip_ansi(text).splitlines():
        if "Last finalized block:" not in line:
            continue
        token = line.split(":", 1)[1].strip().split()[0]
        if BLOCK_HASH.fullmatch(token):
            return token.lower()
    raise ValueError("last finalized block was not in the client output")


def parse_balance(text: str) -> int:
    for line in strip_ansi(text).splitlines():
        if "Balance:" not in line or "CCD" not in line:
            continue
        token = line.split("Balance:", 1)[1].strip().split()[0]
        whole, _, frac = token.partition(".")
        frac = (frac + "000000")[:6]
        return int(whole) * 1_000_000 + int(frac)
    raise ValueError("contract balance was not in the client output")


def parent_id(parent: object) -> int | None:
    if isinstance(parent, dict) and isinstance(parent.get("Some"), list):
        return int(parent["Some"][0])
    return None


def normalize(mandate_id: int, raw: dict) -> dict:
    """Normalize a `getMandate` view.

    v1 stores `spent`. v2 stores `settled` and `refunded`. A closed mandate has
    no spendable balance: a child close releases the remainder to its parent
    without writing that remainder onto the child.
    """
    budget = int(raw["budget"])
    allocated = int(raw["allocated"])
    closed = bool(raw["closed"])
    if "settled" in raw:
        spent = int(raw["settled"])
        refunded = int(raw["refunded"])
        raw_available = budget - spent - refunded - allocated
    else:
        spent = int(raw["spent"])
        refunded = int(raw.get("refunded", 0))
        raw_available = budget - spent - allocated
    view = {
        "id": mandate_id,
        "parent": parent_id(raw["parent"]),
        "issuer": raw["issuer"],
        "holder": raw["holder"],
        "scope": int(raw["scope"]),
        "budget": budget,
        "spent": spent,
        "refunded": refunded,
        "allocated": allocated,
        "available": 0 if closed else raw_available,
        "expires": raw["expires"],
        "delegable": bool(raw["delegable"]),
        "revoked": bool(raw["revoked"]),
        "closed": closed,
    }
    if raw.get("evaluator") is not None:
        view["evaluator"] = raw["evaluator"]
    return view


def held_balance(mandates: list[dict]) -> int:
    total = 0
    for mandate in mandates:
        if mandate["parent"] is None:
            total += mandate["budget"] - mandate["spent"]
        elif not mandate["closed"]:
            total -= mandate["spent"]
    return total


def _run(args: list[str]) -> str:
    completed = subprocess.run(
        ["concordium-client", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return strip_ansi(completed.stdout + "\n" + completed.stderr)


_cached: Snapshot | None = None
_cached_at = 0.0


def recorded_v2_snapshot(live_error: str) -> Snapshot:
    """Closed v2 tree from the finalized testnet record, labeled as such."""
    owner = V2_CONTRACT["owner"]
    orchestrator = V2_CONTRACT["orchestrator"]
    worker = V2_CONTRACT["worker"]
    evaluator = V2_CONTRACT["evaluator"]
    expires = "2027-01-05T19:24:40Z"
    return Snapshot(
        balance=0,
        mandates=[
            {
                "id": 1,
                "parent": None,
                "issuer": owner,
                "holder": orchestrator,
                "evaluator": evaluator,
                "scope": 3,
                "budget": 100_000_000,
                "spent": 25_000_000,
                "refunded": 75_000_000,
                "allocated": 0,
                "available": 0,
                "expires": expires,
                "claim_grace_ms": 15000,
                "delegable": True,
                "revoked": True,
                "closed": True,
            },
            {
                "id": 2,
                "parent": 1,
                "issuer": orchestrator,
                "holder": worker,
                "evaluator": evaluator,
                "scope": 1,
                "budget": 60_000_000,
                "spent": V2_SETTLEMENT["cost"],
                "refunded": 0,
                "allocated": 0,
                "available": 0,
                "expires": expires,
                "claim_grace_ms": 15000,
                "delegable": False,
                "revoked": False,
                "closed": True,
            },
        ],
        block="1f9ac0068badfa9d1f9706f317e837785a5f73b5857d75f9b9a9841193e06a87",
        version="v2",
        source="recorded-v2",
        contract_index=V2_CONTRACT["index"],
        contract_subindex=0,
        module=V2_CONTRACT["module"],
        totals={"total_funded": 100_000_000, "total_settled": 25_000_000, "total_refunded": 75_000_000, "network_id": 2},
        note=(
            "Recorded finalized state for <13269, 0>. Not a fresh node query. Selected with MANDATEGRAPH_SNAPSHOT=recorded."
            if live_error == "MANDATEGRAPH_SNAPSHOT=recorded"
            else f"Recorded finalized state for <13269, 0>. Not a fresh node query. Live read failed: {live_error}"
        ),
    )


def load_snapshot() -> Snapshot:
    global _cached, _cached_at
    if os.environ.get("MANDATEGRAPH_SNAPSHOT", "").strip().lower() == "recorded":
        cfg = load_deployment()
        if cfg.contract_index != V2_CONTRACT["index"]:
            raise ValueError("MANDATEGRAPH_SNAPSHOT=recorded is only defined for the v2 deployment")
        snapshot = recorded_v2_snapshot("MANDATEGRAPH_SNAPSHOT=recorded")
        _cached = snapshot
        _cached_at = time.time()
        return snapshot
    if _cached is not None and time.time() - _cached_at < 20:
        return replace(_cached, cached=True)
    try:
        snapshot = _read_snapshot()
    except DeploymentMismatchError:
        raise
    except Exception as error:
        cfg = load_deployment()
        if cfg.contract_index != V2_CONTRACT["index"]:
            raise
        snapshot = recorded_v2_snapshot(str(error))
    _cached = snapshot
    _cached_at = time.time()
    return snapshot


def _read_snapshot(run=None, deployment: DeploymentConfig | None = None) -> Snapshot:
    cfg = deployment or load_deployment()
    if run is None:
        from app.blockchain.indexer import fetch_snapshot, find_binary

        if find_binary() is not None:
            data = fetch_snapshot(
                contract_index=cfg.contract_index,
                subindex=cfg.contract_subindex,
                endpoint=cfg.endpoint,
            )
            verify_snapshot_matches_deployment(data, cfg)
            return Snapshot(
                balance=data["balance"],
                mandates=data["mandates"],
                block=data["block"],
                version=data["version"],
                source=data["source"],
                contract_index=cfg.contract_index,
                contract_subindex=cfg.contract_subindex,
                module=data.get("module") or cfg.module_ref,
                totals=data.get("totals"),
            )
        run = _run
    schema = cfg.schema_path
    if not schema.is_file():
        raise FileNotFoundError(f"Missing schema at {schema}")
    block = finalized_block(run([*GRPC, "consensus", "status"]))
    shown = run([*GRPC, "contract", "show", cfg.contract_name, "--block", block])
    balance = parse_balance(shown)
    mandates = []
    with tempfile.TemporaryDirectory(prefix="mandategraph-") as directory:
        parameter = Path(directory) / "id.json"
        for mandate_id in range(1, MAX_MANDATES + 1):
            parameter.write_text(f"{mandate_id}\n")
            text = run(
                [
                    *GRPC,
                    "contract",
                    "invoke",
                    cfg.contract_name,
                    "--entrypoint",
                    "getMandate",
                    "--parameter-json",
                    str(parameter),
                    "--schema",
                    str(schema),
                    "--energy",
                    "10000",
                    "--block",
                    block,
                ]
            )
            if "UnknownMandate" in text:
                break
            raw = extract_json(text)
            if raw is None or "budget" not in raw:
                raise ValueError(f"Could not read mandate {mandate_id}")
            mandates.append(normalize(mandate_id, raw))
        else:
            raise ValueError(f"mandate scan stopped at {MAX_MANDATES} without UnknownMandate")
    return Snapshot(
        balance=balance,
        mandates=mandates,
        block=block,
        version=cfg.protocol_version,
        contract_index=cfg.contract_index,
        contract_subindex=cfg.contract_subindex,
        module=cfg.module_ref,
    )


def graph_payload(snapshot: Snapshot) -> dict:
    mandates = []
    for mandate in snapshot.mandates:
        copied = dict(mandate)
        for key in ("budget", "spent", "refunded", "allocated", "available"):
            if key in copied:
                copied[key] = str(copied[key])
        mandates.append(copied)
    cfg = load_deployment()
    roles = dict(cfg.roles) if cfg.contract_index == snapshot.contract_index else {}
    return {
        "version": snapshot.version,
        "source": snapshot.source,
        "contract": {"index": snapshot.contract_index, "subindex": snapshot.contract_subindex},
        "module": snapshot.module,
        "block": snapshot.block,
        "balance": str(snapshot.balance),
        "mandates": mandates,
        "receipts": recorded_receipts(snapshot.contract_index),
        "explorer": explorer_contract_url(snapshot.contract_index, snapshot.contract_subindex),
        "roles": roles,
        "note": snapshot.note,
    }


def main() -> None:
    payload = graph_payload(load_snapshot())
    json.dump(payload, sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
