from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.allocate import PARENT_SCOPE, ROOT_BUDGET, reserve
from app.attacks import run_attacks
from app.chain import Snapshot, load_snapshot
from app.deployment import AGENTS, CONTRACT, EVALUATOR, OWNER, TRANSACTIONS, USED_RECEIPTS
from app.policy import authorize, closed_workflow, invariants
from app.preview import (
    preview_close,
    preview_delegate,
    preview_register,
    preview_revoke,
    preview_root,
    preview_settlement,
)
from app.report import SETTLEMENT_TX, review_settlement, transaction_text

app = FastAPI(
    title="MandateGraph",
    description="Reads contract 13175 on Concordium testnet and previews every entrypoint. Previews do not submit transactions.",
)


def current_snapshot() -> Snapshot:
    return load_snapshot()


def current_settlement_text() -> str:
    return transaction_text(SETTLEMENT_TX)


def _decision(result: tuple[bool, str]) -> dict:
    allowed, reason = result
    return {"allowed": allowed, "reason": reason}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ChildRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    budget: int = Field(ge=0)
    scope: int = Field(ge=0)


class AllocateRequest(BaseModel):
    root_budget: int = Field(default=ROOT_BUDGET, ge=1)
    parent_scope: int = Field(default=PARENT_SCOPE, ge=1)
    requests: list[ChildRequest]


class SettleRequest(BaseModel):
    mandate_id: int = Field(ge=1)
    operation: int = Field(ge=1)
    cost: int = Field(ge=1)


class RegisterRequest(BaseModel):
    sender: str = Field(min_length=1)
    agent: str = Field(min_length=1)


class RootRequest(BaseModel):
    sender: str = Field(min_length=1)
    holder: str = Field(min_length=1)
    scope: int = Field(ge=0)
    budget: int = Field(ge=0)
    expires: str
    delegable: bool = True


class DelegateRequest(BaseModel):
    sender: str = Field(min_length=1)
    parent: int = Field(ge=1)
    holder: str = Field(min_length=1)
    scope: int = Field(ge=0)
    budget: int = Field(ge=0)
    expires: str
    delegable: bool = False


class SettlementRequest(BaseModel):
    sender: str = Field(min_length=1)
    mandate_id: int = Field(ge=1)
    operation: int = Field(ge=1)
    cost: int = Field(ge=1)
    receipt: list[int] = Field(min_length=32, max_length=32)


class MandateAction(BaseModel):
    sender: str = Field(min_length=1)
    mandate_id: int = Field(ge=1)


@app.get("/")
def index() -> dict:
    return {
        "contract": CONTRACT,
        "endpoints": [
            "GET /health",
            "GET /contract",
            "GET /transactions",
            "GET /mandates",
            "GET /mandates/{mandate_id}",
            "GET /verify",
            "GET /evidence",
            "GET /attacks",
            "POST /allocate",
            "POST /authorize",
            "POST /register",
            "POST /roots",
            "POST /delegations",
            "POST /settlements",
            "POST /revocations",
            "POST /closures",
        ],
    }


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/contract")
def contract() -> dict:
    return CONTRACT


@app.get("/transactions")
def transactions() -> dict:
    return {"transactions": TRANSACTIONS}


@app.get("/attacks")
def attacks() -> dict:
    return run_attacks()


@app.get("/mandates")
def mandates(snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    return {"balance": snapshot.balance, "mandates": snapshot.mandates}


@app.get("/mandates/{mandate_id}")
def mandate(mandate_id: int, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    found = next((item for item in snapshot.mandates if item["id"] == mandate_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail="unknown mandate")
    return found


@app.get("/evidence")
def evidence(text: str = Depends(current_settlement_text)) -> dict:
    return review_settlement(text)


@app.get("/verify")
def verify(snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    checks = [*invariants(snapshot), *closed_workflow(snapshot)]
    return {"ok": all(check["ok"] for check in checks), "checks": checks}


@app.post("/allocate")
def allocate_mandates(body: AllocateRequest) -> dict:
    return reserve(
        body.root_budget,
        body.parent_scope,
        [item.model_dump() for item in body.requests],
    )


@app.post("/authorize")
def authorize_settle(body: SettleRequest, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    found = next((item for item in snapshot.mandates if item["id"] == body.mandate_id), None)
    allowed, reason = authorize(found, body.operation, body.cost, _now())
    return {"allowed": allowed, "reason": reason}


@app.post("/register")
def register_agent(body: RegisterRequest) -> dict:
    return _decision(preview_register(body.sender, body.agent, OWNER, AGENTS))


@app.post("/roots")
def create_root(body: RootRequest) -> dict:
    return _decision(
        preview_root(body.sender, body.holder, body.scope, body.budget, body.expires, OWNER, AGENTS, _now())
    )


@app.post("/delegations")
def delegate(body: DelegateRequest, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    return _decision(
        preview_delegate(
            body.sender,
            body.parent,
            body.holder,
            body.scope,
            body.budget,
            body.expires,
            snapshot.mandates,
            AGENTS,
            _now(),
        )
    )


@app.post("/settlements")
def settle_payment(body: SettlementRequest, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    return _decision(
        preview_settlement(
            body.sender,
            EVALUATOR,
            body.mandate_id,
            body.operation,
            body.cost,
            tuple(body.receipt),
            snapshot.mandates,
            USED_RECEIPTS,
            _now(),
        )
    )


@app.post("/revocations")
def revoke(body: MandateAction, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    return _decision(preview_revoke(body.sender, body.mandate_id, snapshot.mandates, OWNER))


@app.post("/closures")
def close(body: MandateAction, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    return _decision(preview_close(body.sender, body.mandate_id, snapshot.mandates, OWNER, _now()))
