import json
import re
import subprocess

from app.chain import GRPC, extract_json, strip_ansi

ACCOUNT = "3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg"
SETTLEMENT_TX = "90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821"
CHILD_BUDGET = 60_000_000
CLAIM = {
    "mandate_id": 2,
    "operation": 1,
    "cost": 25_000_000,
    "receipt": [17] + [0] * 31,
    "evidence": [34] + [0] * 31,
}
TRANSFER = re.compile(
    r"transferred ([0-9]+(?:\.[0-9]+)?) CCD from contract '<13175, 0>' to account '([^']+)'"
)


def micro_from_ccd(token: str) -> int:
    whole, _, frac = token.partition(".")
    frac = (frac + "000000")[:6]
    return int(whole) * 1_000_000 + int(frac)


def hex_bytes(values: list[int]) -> str:
    return "".join(f"{value:02x}" for value in values)


def transaction_text(tx_hash: str) -> str:
    completed = subprocess.run(
        ["concordium-client", *GRPC, "transaction", "status", tx_hash],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return strip_ansi(completed.stdout + "\n" + completed.stderr)


def parse_settlement(text: str) -> dict:
    if 'status "success"' not in text:
        raise ValueError("settlement transaction did not succeed")
    parameter = extract_json(text)
    if parameter is None:
        raise ValueError("settlement parameter was not in the transaction")
    transfer = TRANSFER.search(text)
    if transfer is None:
        raise ValueError("settlement transfer was not in the transaction")
    return {
        "mandate_id": int(parameter["id"]),
        "operation": int(parameter["operation"]),
        "cost": int(parameter["cost"]),
        "receipt": [int(byte) for byte in parameter["receipt"]],
        "evidence": [int(byte) for byte in parameter["evidence"]],
        "paid": micro_from_ccd(transfer.group(1)),
        "paid_to": transfer.group(2),
    }


def review_settlement(text: str) -> dict:
    try:
        settlement = parse_settlement(text)
    except (ValueError, KeyError, TypeError) as error:
        return {"ok": False, "tx": SETTLEMENT_TX, "error": str(error), "agents": []}

    primary_ok = (
        settlement["mandate_id"] == CLAIM["mandate_id"]
        and settlement["operation"] == CLAIM["operation"]
        and settlement["cost"] == CLAIM["cost"]
        and settlement["cost"] <= CHILD_BUDGET
        and settlement["paid"] == CLAIM["cost"]
        and settlement["paid_to"] == ACCOUNT
    )
    subcontractor_ok = (
        settlement["receipt"] == CLAIM["receipt"] and settlement["evidence"] == CLAIM["evidence"]
    )
    operation = "read" if settlement["operation"] == 1 else str(settlement["operation"])
    return {
        "ok": primary_ok and subcontractor_ok,
        "tx": SETTLEMENT_TX,
        "settlement": {
            "mandate_id": settlement["mandate_id"],
            "operation": operation,
            "cost": settlement["cost"],
            "paid_to": settlement["paid_to"],
            "receipt": hex_bytes(settlement["receipt"]),
            "evidence": hex_bytes(settlement["evidence"]),
        },
        "agents": [
            {
                "role": "Primary",
                "ok": primary_ok,
                "detail": (
                    "Accepted the 25 CCD read payment. It stayed inside the 60 CCD reservation and the contract paid the holder."
                    if primary_ok
                    else "Rejected the settlement. The payment, mandate, or recipient does not match the reservation."
                ),
            },
            {
                "role": "Subcontractor",
                "ok": subcontractor_ok,
                "detail": (
                    "The settlement parameter carries the receipt and evidence submitted with the read job."
                    if subcontractor_ok
                    else "Rejected the settlement. The receipt or evidence on the transaction is not the one submitted with the read job."
                ),
            },
        ],
    }


def build_report() -> dict:
    return review_settlement(transaction_text(SETTLEMENT_TX))


if __name__ == "__main__":
    print(json.dumps(build_report()))
