from datetime import datetime, timezone

import json

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from app.agents.commission import run_commission
from app.agents.orchestrator import run as run_workflow
from app.allocate import PARENT_SCOPE, ROOT_BUDGET, reserve
from app.attacks import run_attacks
from app.blockchain.events import Authority, load_authority
from app.chain import Snapshot, load_snapshot
from app.deployment import EVALUATOR, OWNER, load_deployment, public_contract, recorded_receipts
from app.identity.registry import delegation_gate, public_sample, verify_roles
from app.policy import ancestor_status, authorize, closed_workflow, invariants
from app.preview import (
    preview_close,
    preview_delegate,
    preview_register,
    preview_revoke,
    preview_root,
    preview_settlement,
)
from app.report import SETTLEMENT_TX, recorded_v2_evidence, review_settlement, transaction_text
from app.story import execution_story

app = FastAPI(
    title="MandateGraph",
    description=(
        "Default demonstration is Concordium testnet contract <13269, 0>, the closed v2 deployment. "
        "Historical <13175, 0> is selected with MANDATEGRAPH_DEPLOYMENT=v1. "
        "A preview is not final authorization and does not submit a transaction."
    ),
)


def current_snapshot() -> Snapshot:
    return load_snapshot()


def current_authority() -> Authority:
    return load_authority()


def current_settlement_text() -> str:
    return transaction_text(SETTLEMENT_TX)


def _decision(result: tuple[bool, str], *, cached: bool, block: str = "") -> dict:
    allowed, reason = result
    body = {"allowed": allowed, "reason": reason, "final": False, "cached": cached}
    if block:
        body["block"] = block
    return body


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _owner() -> str:
    return load_deployment().roles.get("owner", OWNER)


def _evaluator() -> str:
    return load_deployment().roles.get("evaluator", EVALUATOR)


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
        "contract": public_contract(load_deployment()),
        "endpoints": [
            "GET /health",
            "GET /contract",
            "GET /transactions",
            "GET /mandates",
            "GET /mandates/{mandate_id}",
            "GET /verify",
            "GET /evidence",
            "GET /story",
            "GET /identity",
            "GET /attacks",
            "POST /allocate",
            "POST /authorize",
            "POST /register",
            "POST /roots",
            "POST /delegations",
            "POST /settlements",
            "POST /revocations",
            "POST /closures",
            "POST /workflow",
        ],
    }


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/contract")
def contract() -> dict:
    return public_contract(load_deployment())


@app.get("/transactions")
def transactions() -> dict:
    cfg = load_deployment()
    return {
        "contract": {"index": cfg.contract_index, "subindex": cfg.contract_subindex},
        "protocol_version": cfg.protocol_version,
        "source": "recorded",
        "transactions": recorded_receipts(cfg.contract_index),
    }


@app.get("/story")
def story() -> dict:
    return execution_story()


@app.get("/identity")
def identity() -> dict:
    cfg = load_deployment()
    body = verify_roles(cfg.roles)
    body["contract"] = {"index": cfg.contract_index, "subindex": cfg.contract_subindex}
    body["sample"] = public_sample()
    body["note"] = (
        "CIS-8004 is checked in the application against Concordium's hosted testnet registry. "
        "The mandate contract does not enforce it. A recorded settlement is not a registry proof. "
        "The sample agent is a public registry record and is not one of the mandate accounts."
    )
    return body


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
def evidence() -> dict:
    if load_deployment().protocol_version == "v2":
        return recorded_v2_evidence()
    return review_settlement(transaction_text(SETTLEMENT_TX))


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
    now = _now()
    if found is not None and not found.get("closed") and not found.get("revoked"):
        blocked = ancestor_status(found, snapshot.mandates, now)
        if blocked is not None:
            return _decision((False, blocked), cached=snapshot.cached, block=snapshot.block)
    allowed, reason = authorize(found, body.operation, body.cost, now)
    return _decision((allowed, reason), cached=snapshot.cached, block=snapshot.block)


@app.post("/register")
def register_agent(body: RegisterRequest, authority: Authority = Depends(current_authority)) -> dict:
    return _decision(
        preview_register(body.sender, body.agent, _owner(), set(authority.agents)),
        cached=authority.cached,
    )


@app.post("/roots")
def create_root(body: RootRequest, authority: Authority = Depends(current_authority)) -> dict:
    return _decision(
        preview_root(
            body.sender,
            body.holder,
            body.scope,
            body.budget,
            body.expires,
            _owner(),
            set(authority.agents),
            _now(),
        ),
        cached=authority.cached,
    )


@app.post("/delegations")
def delegate(
    body: DelegateRequest,
    snapshot: Snapshot = Depends(current_snapshot),
    authority: Authority = Depends(current_authority),
) -> dict:
    refused = delegation_gate(body.holder, set(authority.agents))
    if refused is not None:
        return _decision(refused, cached=snapshot.cached or authority.cached, block=snapshot.block)
    return _decision(
        preview_delegate(
            body.sender,
            body.parent,
            body.holder,
            body.scope,
            body.budget,
            body.expires,
            snapshot.mandates,
            set(authority.agents),
            _now(),
        ),
        cached=snapshot.cached or authority.cached,
        block=snapshot.block,
    )


@app.post("/settlements")
def settle_payment(
    body: SettlementRequest,
    snapshot: Snapshot = Depends(current_snapshot),
    authority: Authority = Depends(current_authority),
) -> dict:
    return _decision(
        preview_settlement(
            body.sender,
            _evaluator(),
            body.mandate_id,
            body.operation,
            body.cost,
            tuple(body.receipt),
            snapshot.mandates,
            set(authority.receipts),
            _now(),
        ),
        cached=snapshot.cached or authority.cached,
        block=snapshot.block,
    )


@app.post("/revocations")
def revoke(body: MandateAction, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    return _decision(
        preview_revoke(body.sender, body.mandate_id, snapshot.mandates, _owner()),
        cached=snapshot.cached,
        block=snapshot.block,
    )


@app.post("/closures")
def close(body: MandateAction, snapshot: Snapshot = Depends(current_snapshot)) -> dict:
    return _decision(
        preview_close(body.sender, body.mandate_id, snapshot.mandates, _owner(), _now()),
        cached=snapshot.cached,
        block=snapshot.block,
    )


@app.post("/workflow")
async def workflow(request: Request) -> dict:
    raw = (await request.body()).strip()
    if not raw:
        return run_workflow()
    try:
        objective = json.loads(raw)
    except json.JSONDecodeError as error:
        raise HTTPException(status_code=400, detail="workflow body must be JSON") from error
    if not isinstance(objective, dict):
        raise HTTPException(status_code=400, detail="workflow body must be an object")
    if not objective:
        return run_workflow()
    return run_commission(objective)
