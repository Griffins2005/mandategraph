"""Authoritative deployment bindings and the two closed Concordium testnet records.

`<13175, 0>` is the historical v1 instance. `<13269, 0>` is the verifiable v2
instance. `DeploymentConfig` binds network, contract, module, protocol version,
schema, deployment block, and canonical roles so those records cannot be mixed.
The default loader returns the v2 instance. `MANDATEGRAPH_DEPLOYMENT=v1` selects the historical one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path

from app.parameters import canonical_account_id, decode_concordium_account

REPO = Path(__file__).resolve().parents[2]


def _manifest_schema_path(schema: Path) -> str:
    """Store a repo-relative schema path so a manifest survives a checkout move."""
    try:
        return schema.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(schema)

OWNER = "3N1BvFQw3cHhVxxe3fgAbA3LZtTRMZhx4WhEJpwJjXyG837Gcg"
EVALUATOR = OWNER
AGENTS = {OWNER}
USED_RECEIPTS = {(17,) + (0,) * 31}

CONTRACT = {
    "index": 13175,
    "subindex": 0,
    "name": "mandategraph",
    "module": "68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749",
    "owner": OWNER,
    "evaluator": EVALUATOR,
}

V2_CONTRACT = {
    "index": 13269,
    "subindex": 0,
    "name": "mandategraph_v2",
    "module": "bef440e55c7aade446b1e16a884b917b56db36041e4acc115da77f3c0c22d598",
    "owner": OWNER,
    "orchestrator": "3xeGRMBd3JtS7MXJVz3v4SyxN6ax8mwdcDL4w8pZyKqHuHXa5E",
    "worker": "32YbTAHTmUrm2KcVF9NkweZNHufH6NipYGQMwS49BKHWy8XXgs",
    "evaluator": "396JdNWDzNvxkdrxfkGiVqmD2G2CFqRj8du8zAYFVhpLhmeweF",
    "init_height": 51762740,
    "init_block": "771e2e161977e35213fdbb732ad1f8995ec4bbbceb34f34654759c1470a823e6",
}

TRANSACTIONS = [
    {"ok": True, "kind": "deploy", "hash": "1dfcd53081e5e8b06b456e66fe97584127f03ccb00e3d421966b7c71fa63be0e", "summary": "Module deployed", "detail": "420.75 CCD"},
    {"ok": True, "kind": "init", "hash": "632cc22323be04fca1b532c9f0a30b0207938a0d9a045e4744c975276203f0ae", "summary": "Contract 13175,0 initialized", "detail": "8.82 CCD"},
    {"ok": True, "kind": "registerAgent", "hash": "1abfe0896f01a84dc1b1b024751020d08b992009f5e1a42915c0f5839feeae50", "summary": "Owner registered as an agent", "detail": "8.19 CCD"},
    {"ok": True, "kind": "createRoot", "hash": "2316876cc05dbc8dadcaea852486f4af18c8ab381599ed6cab6f174eb5847bf0", "summary": "Root funded with 100 CCD", "detail": "9.30 CCD"},
    {"ok": True, "kind": "delegate", "hash": "7fb0dd750dcb640fc2a154f41481712a410eb7ae0177ce20a508b9fa91d95e5e", "summary": "Child reserved 60 CCD", "detail": "11.19 CCD"},
    {"ok": False, "kind": "delegate", "hash": "a819c68331c04bface3fa93a84329d503420b928995da2d5a31f093ebd295ff4", "summary": "50 CCD overspend rejected", "detail": "BudgetExceeded · code -15 · 5.61 CCD"},
    {"ok": True, "kind": "settle", "hash": "90ba244928488404c2f2767c730dd9179a1c3f0914cd6d6ead1aaae580bd5821", "summary": "Paid 25 CCD on mandate 2", "detail": "13.84 CCD"},
    {"ok": True, "kind": "revoke", "hash": "ba83c4956cf9529b56353f02198b99fc2f9e6161a611329eb5f0725e9249c8ab", "summary": "Root revoked", "detail": "8.73 CCD"},
    {"ok": True, "kind": "close", "hash": "2c69df9a3d77f00a82582bd15dfd9e25f64f53efa65ac4fd3d53377f756b2b6d", "summary": "Child closed, 35 CCD released", "detail": "10.06 CCD"},
    {"ok": True, "kind": "close", "hash": "45f9d52ff8950e0387935fb08d49bea0f7d8fd23ac06bde1208e09f4f20025ff", "summary": "Root closed, 75 CCD refunded", "detail": "11.10 CCD"},
]

V2_TRANSACTIONS = [
    {"ok": True, "kind": "deploy", "hash": "b0ecca08fe83c7241e3884446b117771061b5b1c1d510ae28ea730413944fa16", "summary": "Verifiable v2 module deployed", "detail": "module bef440e55c7aade4…"},
    {"ok": True, "kind": "init", "hash": "30270d3a3d9cde071c654fc03a3780b3b964da6d69f9fba1a8411d6e76e44031", "summary": "Contract 13269,0 initialized", "detail": "12.139615 CCD"},
    {"ok": True, "kind": "registerAgent", "hash": "773dd39bf91b13451d5a69cb12b9b23420c96cc92cd9a5f1ce3d583e2b116b93", "summary": "Orchestrator registered", "detail": "11.243118 CCD"},
    {"ok": True, "kind": "registerAgent", "hash": "bc43f97ca2a3faee7a425ca0035ff4ba9cc859106aab2ee0353b66ce6ea8d43a", "summary": "Worker registered", "detail": "11.907580 CCD"},
    {"ok": True, "kind": "createRoot", "hash": "e0e4f23182c83217f1bedb820198a4cd4965da90fd831cd600b9e5b101102224", "summary": "Root funded with 100 CCD", "detail": "13.774007 CCD"},
    {"ok": True, "kind": "delegate", "hash": "c25d4c12f944033e340aecbdbdcb52d1cf6c20fd4e59aa4aeb9e84b4a6adcbe4", "summary": "Child reserved 60 CCD", "detail": "17.222782 CCD"},
    {"ok": False, "kind": "delegate", "hash": "c738d8528312696f201841a2b6e9e9009c74fb7d3c6dcc102b0f1568150ccf14", "summary": "50 CCD overspend rejected", "detail": "BudgetExceeded · code -18 · 7.815114 CCD"},
    {"ok": False, "kind": "delegate", "hash": "4c23d84addf7241efa2dbd1af9b1ee4c572dadcb64e6a60201b559d38e22f7ac", "summary": "Evaluator substitution rejected", "detail": "Unauthorized · code -4 · 8.152609 CCD"},
    {"ok": True, "kind": "settleWithVoucher", "hash": "5c5a9f618e45abf01d42580388a4d34290a26d0b503ad0a4c2fb9ad962b9ea1d", "summary": "Paid 25 CCD on mandate 2 by voucher", "detail": "23.540263 CCD"},
    {"ok": False, "kind": "settleWithVoucher", "hash": "39f675ebe8e598b6e7470e63bcea711a8065220d031c59b1992ec14ea4775d8c", "summary": "Voucher replay rejected", "detail": "DuplicateReceipt · code -25 · 12.624415 CCD"},
    {"ok": True, "kind": "revoke", "hash": "4d4ff7b7f722d3e3a66543d86e54da8ea1a80f5aff87d3112fa1b21d8b83addf", "summary": "Root revoked", "detail": "12.740429 CCD"},
    {"ok": False, "kind": "close", "hash": "2c95ac0be229786988a4bc98548cd321485910bfbb70ca6d45a7510f8c326f83", "summary": "Close inside grace rejected", "detail": "NotClosable · code -28 · 7.097938 CCD"},
    {"ok": True, "kind": "close", "hash": "b8784ffa772dac441a5390998213bd385edee083e4367ddaa96e05aa4f437672", "summary": "Child closed, 35 CCD released", "detail": "15.029066 CCD"},
    {"ok": True, "kind": "close", "hash": "e953c477098c53785b940c9e0f12dec94e65bed8685642d6068aa72d586d6989", "summary": "Root closed, 75 CCD refunded", "detail": "15.598588 CCD"},
]


def recorded_receipts(contract_index: int) -> list[dict]:
    """Historical receipts for a known testnet instance. Other indexes have none."""
    if contract_index == V2_CONTRACT["index"]:
        return V2_TRANSACTIONS
    if contract_index == CONTRACT["index"]:
        return TRANSACTIONS
    return []


class DeploymentMismatchError(ValueError):
    """Raised when on-chain contract metadata contradicts the authoritative DeploymentConfig."""


@dataclass(frozen=True)
class DeploymentConfig:
    network: str
    network_id: int
    endpoint: str
    contract_index: int
    contract_subindex: int
    contract_name: str
    protocol_version: str
    module_ref: str
    schema_path: Path
    deployment_block_height: int
    deployment_block_hash: str = ""
    roles: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.network not in ("testnet", "local", "mainnet"):
            raise ValueError(f"unsupported network: {self.network!r}")
        if self.protocol_version not in ("v1", "v2"):
            raise ValueError(f"unsupported protocol_version: {self.protocol_version!r}")
        if len(self.module_ref) != 64 or any(c not in "0123456789abcdefABCDEF" for c in self.module_ref):
            raise ValueError(f"module_ref must be a 64-hex hash, got {self.module_ref!r}")
        if self.contract_index < 0 or self.contract_subindex < 0:
            raise ValueError("contract index and subindex must be non-negative")
        for role, addr in self.roles.items():
            if decode_concordium_account(addr) is None:
                raise ValueError(f"role {role!r} has invalid Concordium Base58Check address: {addr!r}")
        # For v2 deployments, enforce distinct 29-byte canonical accounts across the 4 core roles.
        if self.protocol_version == "v2" and self.roles:
            core = [r for r in ("owner", "orchestrator", "worker", "evaluator") if r in self.roles]
            seen: dict[bytes, str] = {}
            for role in core:
                cid = canonical_account_id(self.roles[role])
                assert cid is not None
                if cid in seen:
                    raise ValueError(
                        f"v2 role separation violated: {seen[cid]!r} and {role!r} alias the same 29-byte Concordium account"
                    )
                seen[cid] = role

    def to_dict(self) -> dict:
        return {
            "network": self.network,
            "network_id": self.network_id,
            "endpoint": self.endpoint,
            "contract": {
                "index": self.contract_index,
                "subindex": self.contract_subindex,
                "name": self.contract_name,
            },
            "protocol_version": self.protocol_version,
            "module_ref": self.module_ref.lower(),
            "schema_path": _manifest_schema_path(self.schema_path),
            "deployment_block": {
                "height": self.deployment_block_height,
                "hash": self.deployment_block_hash,
            },
            "roles": dict(self.roles),
        }

    @classmethod
    def from_dict(cls, data: dict, *, allow_mainnet: bool = False) -> "DeploymentConfig":
        network = str(data["network"])
        network_id = int(data["network_id"])
        if (network == "mainnet" or network_id == 1) and not allow_mainnet:
            raise ValueError("mainnet deployment configuration is blocked by default")
        contract = data["contract"]
        dep_block = data.get("deployment_block", {})
        schema = Path(data["schema_path"])
        if not schema.is_absolute():
            schema = (REPO / schema).resolve()
        return cls(
            network=network,
            network_id=network_id,
            endpoint=str(data["endpoint"]),
            contract_index=int(contract["index"]),
            contract_subindex=int(contract.get("subindex", 0)),
            contract_name=str(contract.get("name", f"<{contract['index']},{contract.get('subindex', 0)}>")),
            protocol_version=str(data["protocol_version"]),
            module_ref=str(data["module_ref"]).lower(),
            schema_path=schema,
            deployment_block_height=int(dep_block.get("height", 0)),
            deployment_block_hash=str(dep_block.get("hash", "")),
            roles={str(k): str(v) for k, v in data.get("roles", {}).items()},
        )


V1_DEPLOYMENT = DeploymentConfig(
    network="testnet",
    network_id=2,
    endpoint="https://grpc.testnet.concordium.com:20000",
    contract_index=13175,
    contract_subindex=0,
    contract_name="mandategraph",
    protocol_version="v1",
    module_ref="68085a301436910f6ad3b969804b5c7b0e4c08f954d11541a66f4abef9f17749",
    schema_path=REPO / "contracts" / "mandate" / ".deploy" / "schema.bin",
    deployment_block_height=51419754,
    roles={"owner": OWNER, "evaluator": EVALUATOR},
)


def explorer_contract_url(index: int, subindex: int = 0) -> str:
    return (
        "https://testnet.ccdscan.io/?dcount=1&dentity=contract"
        f"&dcontractAddressIndex={index}&dcontractAddressSubIndex={subindex}"
    )


def public_contract(cfg: "DeploymentConfig") -> dict:
    """Deployment facts the API and dashboard may show. No keys and no local paths."""
    return {
        "index": cfg.contract_index,
        "subindex": cfg.contract_subindex,
        "name": cfg.contract_name,
        "module": cfg.module_ref,
        "protocol_version": cfg.protocol_version,
        "network": cfg.network,
        "network_id": cfg.network_id,
        "roles": dict(cfg.roles),
        "explorer": explorer_contract_url(cfg.contract_index, cfg.contract_subindex),
        "historical": cfg.protocol_version == "v1",
    }


V2_DEPLOYMENT = DeploymentConfig(
    network="testnet",
    network_id=2,
    endpoint="https://grpc.testnet.concordium.com:20000",
    contract_index=V2_CONTRACT["index"],
    contract_subindex=V2_CONTRACT["subindex"],
    contract_name=V2_CONTRACT["name"],
    protocol_version="v2",
    module_ref=V2_CONTRACT["module"],
    schema_path=REPO / "contracts" / "mandate" / ".deploy-v2" / "schema.bin",
    deployment_block_height=V2_CONTRACT["init_height"],
    deployment_block_hash=V2_CONTRACT["init_block"],
    roles={
        "owner": V2_CONTRACT["owner"],
        "orchestrator": V2_CONTRACT["orchestrator"],
        "worker": V2_CONTRACT["worker"],
        "evaluator": V2_CONTRACT["evaluator"],
    },
)

V2_SETTLEMENT = {
    "hash": "5c5a9f618e45abf01d42580388a4d34290a26d0b503ad0a4c2fb9ad962b9ea1d",
    "mandate_id": 2,
    "operation": 1,
    "cost": 25_000_000,
    "receipt": "13b0b14fbb6f5c3f4bec14b4213a4fa1a83fcbbbe3cfab1445e5cbc7b1917a8b",
    "evidence": "9acd5510a16e777288e1103726ee8e5c966d325d9b214b1fd0c264bf6f9ac224",
    "paid_to": V2_CONTRACT["worker"],
    "evaluator": V2_CONTRACT["evaluator"],
    "via_voucher": True,
    "fee_micro_ccd": 23_540_263,
}


def load_deployment(
    path: Path | None = None,
    *,
    env: dict[str, str] | None = None,
    allow_mainnet: bool = False,
) -> DeploymentConfig:
    """Load a manifest file, or the recorded v2 deployment. `v1` and `historical` select `<13175, 0>`."""
    source_env = os.environ if env is None else env
    manifest_path = path
    if manifest_path is None:
        raw = source_env.get("MANDATEGRAPH_DEPLOYMENT_FILE", "").strip()
        if raw:
            manifest_path = Path(raw)
    if manifest_path is None:
        choice = source_env.get("MANDATEGRAPH_DEPLOYMENT", "v2").strip().lower()
        if choice in ("v1", "historical"):
            return V1_DEPLOYMENT
        if choice in ("", "v2"):
            return V2_DEPLOYMENT
        raise ValueError(f"unsupported MANDATEGRAPH_DEPLOYMENT {choice!r}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    return DeploymentConfig.from_dict(data, allow_mainnet=allow_mainnet)


def verify_snapshot_matches_deployment(
    snapshot_data: dict,
    deployment: DeploymentConfig,
    *,
    require_complete: bool = False,
) -> None:
    """Reject any mismatch between live on-chain instance metadata and the authoritative deployment config.

    A v2 snapshot that omits its module reference or on-chain network id is a
    failed verification. `require_complete` also demands the contract address
    and the finalized block hash, which executable voucher construction needs.
    """
    actual_version = snapshot_data.get("version")
    if actual_version != deployment.protocol_version:
        raise DeploymentMismatchError(
            f"protocol version mismatch: deployment expects {deployment.protocol_version!r}, on-chain reports {actual_version!r}"
        )
    actual_module = (snapshot_data.get("module") or "").lower()
    if deployment.protocol_version == "v2" and not actual_module:
        raise DeploymentMismatchError("v2 snapshot is missing the module reference")
    if actual_module and actual_module != deployment.module_ref.lower():
        raise DeploymentMismatchError(
            f"module reference mismatch: deployment expects {deployment.module_ref}, on-chain reports {actual_module}"
        )
    totals = snapshot_data.get("totals")
    if deployment.protocol_version == "v2" and (not isinstance(totals, dict) or "network_id" not in totals):
        raise DeploymentMismatchError("v2 snapshot is missing on-chain network_id")
    if isinstance(totals, dict) and "network_id" in totals:
        if int(totals["network_id"]) != deployment.network_id:
            raise DeploymentMismatchError(
                f"network_id mismatch: deployment expects {deployment.network_id}, on-chain getTotals reports {totals['network_id']}"
            )
    contract = snapshot_data.get("contract") if isinstance(snapshot_data.get("contract"), dict) else {}
    has_address = "index" in contract or "contract_index" in snapshot_data
    if require_complete or has_address:
        index = contract.get("index", snapshot_data.get("contract_index"))
        subindex = contract.get("subindex", snapshot_data.get("contract_subindex"))
        if index is None or subindex is None:
            if require_complete or deployment.protocol_version == "v2":
                raise DeploymentMismatchError("snapshot is missing the contract address")
        elif int(index) != deployment.contract_index or int(subindex) != deployment.contract_subindex:
            raise DeploymentMismatchError(
                f"contract mismatch: deployment expects <{deployment.contract_index},{deployment.contract_subindex}>, "
                f"snapshot reports <{index},{subindex}>"
            )
    if require_complete:
        block = str(snapshot_data.get("block") or "")
        if len(block) != 64 or any(ch not in "0123456789abcdef" for ch in block.lower()):
            raise DeploymentMismatchError("snapshot is missing a 64-hex finalized block hash")
