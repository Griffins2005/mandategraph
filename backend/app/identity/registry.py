"""Allowlist checks, plus a live CIS-8004 lookup that does not invent registrations.

The testnet registry address comes from Concordium's hosted Agent Registry MCP
`contract_info` for `network=testnet`: CIS-8004 `<12802, 0>`. The MandateGraph
accounts used on `<13269, 0>` are not registered there. The contract itself
does not enforce CIS-8004.
"""

from __future__ import annotations

import json
import os
import urllib.request

from app.parameters import same_concordium_account

MCP_URL = "https://agent-registry-mcp.concordium.com/mcp"
TESTNET_CIS8004 = {
    "index": 12802,
    "subindex": 0,
    "module": "0e57473715d1c2a364fa626b8783688db32b7fac9d0e2fc97043da91e1a7d3eb",
    "standard": "CIS-8004",
    "source": MCP_URL,
    "tool": "contract_info",
    "network": "testnet",
}


def lookup(account: str, allowlist: frozenset[str]) -> dict:
    registered = account in allowlist
    return {
        "account": account,
        "registered": registered,
        "mechanism": "account allowlist",
        "cis8004": False,
        "cis8004_registered": False,
        "reason": "registered" if registered else "agent not allowlisted",
    }


def counterparty_allowed(allowlist_hit: dict, registry_hit: dict | None, *, require_registry: bool) -> dict:
    """Allowlist is the contract rule. Registry is an application rule, and only when required."""
    if not allowlist_hit.get("registered"):
        return {
            "allowed": False,
            "reason": allowlist_hit.get("reason", "agent not allowlisted"),
            "cis8004_registered": False,
        }
    registered = bool(registry_hit and registry_hit.get("cis8004_registered"))
    if require_registry and not registered:
        return {
            "allowed": False,
            "reason": (registry_hit or {}).get("reason")
            or "CIS-8004 registration is required and this account has none on the testnet registry",
            "cis8004_registered": False,
        }
    reason = "registered on the instance allowlist"
    if registered:
        reason += "; CIS-8004 agent record found"
    else:
        reason += "; not a CIS-8004 registration"
    return {"allowed": True, "reason": reason, "cis8004_registered": registered}


def _mcp(tool: str, arguments: dict, *, timeout: float = 8) -> dict:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    ).encode()
    request = urllib.request.Request(
        MCP_URL,
        data=body,
        headers={"content-type": "application/json", "accept": "application/json, text/event-stream"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.load(response)
    if payload.get("error"):
        raise RuntimeError(payload["error"])
    result = payload["result"]
    if result.get("isError"):
        raise RuntimeError(result["content"][0]["text"])
    return json.loads(result["content"][0]["text"])


# Public agent retrieved from `agent_of` on 2026-12-07. Not a MandateGraph role.
RECORDED_SAMPLE = {
    "network": "testnet",
    "token_id": "1852",
    "token_id_u64": 1852,
    "token_address": "JyP9V26pc9HgzyMdCBsnn",
    "owner_account": "45GYzCjNUQurQEN8TRmWDjdYhfKJgrusZ6jUGs373NamwjmRh6",
    "agent_wallet": "45GYzCjNUQurQEN8TRmWDjdYhfKJgrusZ6jUGs373NamwjmRh6",
    "status": "Active",
    "agent_uri": "https://registry-testnet.modernmiracle.org/agents/1852/.well-known/agent-card.json",
    "metadata_hash_hex": "8e001d7872023f95f7039c0cf5f0dc170f226d91f65376448b074722fcea10cc",
    "external_reference_contract": {"index": 12801, "subindex": 0, "kind": "Cis8"},
    "registered_at": "2026-12-07T00:16:41.033+00:00",
    "registration_tx": "976136eee0d224dfc7875898b1463f158f5492233ac2e6d5f18bd75d7091d63f",
    "source_tool": "agent_of",
}


def _same_account(left: object, right: object) -> bool:
    if same_concordium_account(left, right):
        return True
    return isinstance(left, str) and isinstance(right, str) and left != "" and left == right


def _classify(account: str, agents: list, *, network: str | None) -> tuple[list, list]:
    """Bind an agent only with Active status, testnet, and an explicit matching wallet.

    A missing status is not treated as Active. A missing wallet is not filled in
    from the owner. Comparison uses Concordium's canonical account identity.
    """
    bound, mismatched = [], []
    for agent in agents:
        owner = agent.get("owner_account")
        wallet = agent.get("agent_wallet")
        agent_network = agent.get("network") or network
        if (
            agent.get("status") == "Active"
            and agent_network == "testnet"
            and wallet
            and _same_account(owner, account)
            and _same_account(wallet, account)
        ):
            bound.append(agent)
        else:
            mismatched.append(agent)
    return bound, mismatched


def agents_by_owner(account: str, *, transport=None) -> dict:
    """Return the hosted registry's owner lookup. `transport` replaces the HTTP call in tests."""
    if transport is None:
        raw = _mcp("agents_by_owner", {"network": "testnet", "owner_account": account})
    else:
        raw = transport(account)
    agents = list(raw.get("agents") or [])
    network = raw.get("network")
    bound, mismatched = _classify(account, agents, network=network if isinstance(network, str) else None)
    if bound:
        reason = "CIS-8004 agent owned by this account, and its wallet is the same account"
    elif mismatched and any(not item.get("agent_wallet") or not _same_account(item.get("agent_wallet"), account) for item in mismatched):
        reason = "CIS-8004 record does not bind this account as both owner and agent wallet"
    elif mismatched and any(item.get("status") != "Active" for item in mismatched):
        reason = "CIS-8004 record is not Active"
    elif mismatched and any((item.get("network") or network) != "testnet" for item in mismatched):
        reason = "CIS-8004 record is not on the testnet registry"
    elif mismatched:
        reason = "CIS-8004 record does not bind this account as both owner and agent wallet"
    else:
        reason = "no CIS-8004 agent owned by this account"
    return {
        "account": account,
        "network": raw.get("network", "testnet"),
        "registry": dict(TESTNET_CIS8004),
        "cis8004_registered": bool(bound),
        "agents": bound,
        "mismatched": mismatched,
        "reason": reason,
        "source": MCP_URL,
        "live_query": transport is None,
    }


def verify_roles(roles: dict[str, str], *, transport=None) -> dict:
    verdicts = []
    for role, account in roles.items():
        try:
            found = agents_by_owner(account, transport=transport)
            found["role"] = role
            found["ok"] = True
        except Exception as error:
            found = {
                "role": role,
                "account": account,
                "ok": False,
                "cis8004_registered": False,
                "error": str(error),
                "registry": dict(TESTNET_CIS8004),
                "live_query": transport is None,
            }
        verdicts.append(found)
    return {
        "registry": dict(TESTNET_CIS8004),
        "enforced_by_mandate_contract": False,
        "roles": verdicts,
        "ok": all(item["ok"] for item in verdicts),
    }


def _sample_from(raw: dict, *, live: bool) -> dict:
    from app.deployment import load_deployment

    owner = raw.get("owner_account") or ""
    wallet = raw.get("agent_wallet") or ""
    external = raw.get("external_reference") or {}
    contract = external.get("contract_address") or RECORDED_SAMPLE["external_reference_contract"]
    roles = set(load_deployment().roles.values())
    return {
        "network": raw.get("network", "testnet"),
        "token_id": str(raw.get("token_id_u64") or raw.get("token_id") or ""),
        "token_address": raw.get("token_address", ""),
        "owner_account": owner,
        "agent_wallet": wallet,
        "status": raw.get("status"),
        "agent_uri": raw.get("agent_uri", ""),
        "metadata_hash_hex": raw.get("metadata_hash_hex", ""),
        "external_reference_contract": {
            "index": contract.get("index"),
            "subindex": contract.get("subindex"),
            "kind": external.get("kind", contract.get("kind")),
        },
        "registered_at": raw.get("registered_at", ""),
        "owner_matches_wallet": bool(owner) and owner == wallet,
        "mandategraph_role": owner in roles or wallet in roles,
        "binding": (
            "owner account and agent wallet are the same Concordium account"
            if owner and owner == wallet
            else "agent wallet differs from the owner account"
        ),
        "source": MCP_URL,
        "source_tool": "agent_of",
        "live_query": live,
        "note": "Public testnet agent. Not a MandateGraph owner, orchestrator, worker, or evaluator.",
    }


def public_sample(*, transport=None) -> dict:
    """Return one real CIS-8004 agent. A failed live read returns the recorded sample, labeled as such."""
    if transport is None:
        try:
            raw = _mcp("agent_of", {"network": "testnet", "token_id": RECORDED_SAMPLE["token_id_u64"]})
        except Exception as error:
            sample = _sample_from(RECORDED_SAMPLE, live=False)
            sample["error"] = str(error)
            sample["note"] = "Recorded registry evidence. Not a fresh query. " + sample["note"]
            return sample
    else:
        raw = transport(RECORDED_SAMPLE["token_id_u64"])
    return _sample_from(raw, live=transport is None)


def registry_required(environ: dict[str, str] | None = None) -> bool:
    source = os.environ if environ is None else environ
    return source.get("MANDATEGRAPH_REQUIRE_REGISTRY", "").strip().lower() in {"1", "true", "yes"}


def live_delegation_decision(
    holder: str,
    allowlist: set[str] | frozenset[str],
    *,
    transport=None,
) -> dict:
    """Decide whether a live `delegate` or `createRoot` may give this holder a mandate.

    When the flag is off, the record says the check was not required. When it is
    on, a missing, inactive, or mismatched registry record is a refusal. The
    mandate contract does not apply this decision.
    """
    if not registry_required():
        return {"required": False, "allowed": True, "holder": holder, "enforced_by_mandate_contract": False}
    refused = delegation_gate(holder, allowlist, transport=transport)
    if refused is not None:
        return {
            "required": True,
            "allowed": False,
            "holder": holder,
            "reason": refused[1],
            "enforced_by_mandate_contract": False,
        }
    report = agents_by_owner(holder, transport=transport)
    agent = report["agents"][0]
    return {
        "required": True,
        "allowed": True,
        "holder": holder,
        "token_id": str(agent.get("token_id_u64") or agent.get("token_id") or ""),
        "owner_account": agent.get("owner_account"),
        "agent_wallet": agent.get("agent_wallet"),
        "status": agent.get("status"),
        "network": report.get("network"),
        "registry_index": report["registry"]["index"],
        "reason": report["reason"],
        "enforced_by_mandate_contract": False,
    }


def delegation_gate(holder: str, allowlist: set[str] | frozenset[str], *, transport=None) -> tuple[bool, str] | None:
    """Refuse a new holder when `MANDATEGRAPH_REQUIRE_REGISTRY` is set and the account has no CIS-8004 agent.

    The default is off. The mandate contract does not perform this check.
    """
    if not registry_required():
        return None
    try:
        report = agents_by_owner(holder, transport=transport)
    except Exception as error:
        return False, f"CIS-8004 lookup failed: {error}"
    decision = counterparty_allowed(lookup(holder, frozenset(allowlist)), report, require_registry=True)
    if decision["allowed"]:
        return None
    return False, decision["reason"]


if __name__ == "__main__":
    import json

    from app.deployment import load_deployment

    cfg = load_deployment()
    body = verify_roles(cfg.roles)
    body["sample"] = public_sample()
    body["contract"] = {"index": cfg.contract_index, "subindex": cfg.contract_subindex}
    body["note"] = (
        "CIS-8004 is checked in the application against Concordium's hosted testnet registry. "
        "The mandate contract does not enforce it. The sample agent is not one of the mandate accounts."
    )
    print(json.dumps(body))
