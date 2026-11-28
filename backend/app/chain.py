import json
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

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


@dataclass(frozen=True)
class Snapshot:
    balance: int
    mandates: list[dict]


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
    budget = int(raw["budget"])
    spent = int(raw["spent"])
    allocated = int(raw["allocated"])
    return {
        "id": mandate_id,
        "parent": parent_id(raw["parent"]),
        "issuer": raw["issuer"],
        "holder": raw["holder"],
        "scope": int(raw["scope"]),
        "budget": budget,
        "spent": spent,
        "allocated": allocated,
        "available": budget - spent - allocated,
        "expires": raw["expires"],
        "delegable": bool(raw["delegable"]),
        "revoked": bool(raw["revoked"]),
        "closed": bool(raw["closed"]),
    }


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


def load_snapshot() -> Snapshot:
    global _cached, _cached_at
    if _cached is not None and time.time() - _cached_at < 20:
        return _cached
    snapshot = _read_snapshot()
    _cached = snapshot
    _cached_at = time.time()
    return snapshot


def _read_snapshot() -> Snapshot:
    if not SCHEMA.is_file():
        raise FileNotFoundError(f"Missing schema at {SCHEMA}")
    shown = _run([*GRPC, "contract", "show", "mandategraph"])
    balance = parse_balance(shown)
    mandates = []
    parameter = SCHEMA.parent / "id.json"
    for mandate_id in range(1, 17):
        parameter.write_text(f"{mandate_id}\n")
        text = _run(
            [
                *GRPC,
                "contract",
                "invoke",
                "mandategraph",
                "--entrypoint",
                "getMandate",
                "--parameter-json",
                str(parameter),
                "--schema",
                str(SCHEMA),
                "--energy",
                "10000",
            ]
        )
        if "UnknownMandate" in text:
            break
        raw = extract_json(text)
        if raw is None or "budget" not in raw:
            raise ValueError(f"Could not read mandate {mandate_id}")
        mandates.append(normalize(mandate_id, raw))
    return Snapshot(balance=balance, mandates=mandates)
