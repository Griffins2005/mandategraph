//! Binary decoders and pure event-sourced state fold for MandateGraph v1 & v2.
//!
//! Decodes raw `ContractEvent` and `ReturnValue` bytes directly from Concordium
//! gRPC v2 without shelling out to `concordium-client` or scraping CLI text.

use concordium_contracts_common as concordium_std;
use concordium_contracts_common::{from_bytes, AccountAddress, Deserial, Serial, Timestamp};
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum ProtocolVersion {
    V1,
    V2,
}

/// On-chain Mandate layout for deployed v1 instances (e.g. testnet `<13175,0>`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serial, Deserial)]
pub struct MandateV1 {
    pub parent: Option<u64>,
    pub issuer: AccountAddress,
    pub holder: AccountAddress,
    pub scope: u32,
    pub budget: u64,
    pub spent: u64,
    pub allocated: u64,
    pub expires: Timestamp,
    pub delegable: bool,
    pub revoked: bool,
    pub closed: bool,
}

/// On-chain Mandate layout for hardened v2 instances (`contracts/mandate/src`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serial, Deserial)]
pub struct MandateV2 {
    pub parent: Option<u64>,
    pub issuer: AccountAddress,
    pub holder: AccountAddress,
    pub evaluator: AccountAddress,
    pub scope: u32,
    pub budget: u64,
    pub settled: u64,
    pub refunded: u64,
    pub allocated: u64,
    pub active_children: u16,
    pub open_descendants: u32,
    pub expires: Timestamp,
    pub claim_grace_ms: u64,
    pub revoked_at: Option<Timestamp>,
    pub delegable: bool,
    pub closed: bool,
}

/// On-chain `Totals` view returned by v2 `mandate.getTotals`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serial, Deserial)]
pub struct TotalsV2 {
    pub owner: AccountAddress,
    pub default_evaluator: AccountAddress,
    pub network_id: u64,
    pub mandate_count: u64,
    pub total_funded: u64,
    pub total_settled: u64,
    pub total_refunded: u64,
    pub balance: u64,
}

/// Binary `Event` enum emitted by v1 contracts.
#[derive(Debug, Clone, PartialEq, Eq, Serial, Deserial)]
pub enum EventV1 {
    AgentRegistered {
        agent: AccountAddress,
    },
    Created {
        id: u64,
        parent: Option<u64>,
        issuer: AccountAddress,
        holder: AccountAddress,
        scope: u32,
        budget: u64,
        expires: Timestamp,
        delegable: bool,
    },
    Settled {
        id: u64,
        operation: u32,
        cost: u64,
        receipt: [u8; 32],
        evidence: [u8; 32],
        evaluator: AccountAddress,
    },
    Revoked {
        id: u64,
        actor: AccountAddress,
    },
    Closed {
        id: u64,
        released: u64,
        refunded_to_owner: bool,
    },
}

/// Binary `Event` enum emitted by v2 contracts.
#[derive(Debug, Clone, PartialEq, Eq, Serial, Deserial)]
pub enum EventV2 {
    AgentRegistered {
        agent: AccountAddress,
    },
    Created {
        id: u64,
        parent: Option<u64>,
        issuer: AccountAddress,
        holder: AccountAddress,
        evaluator: AccountAddress,
        scope: u32,
        budget: u64,
        expires: Timestamp,
        claim_grace_ms: u64,
        delegable: bool,
    },
    Settled {
        id: u64,
        operation: u32,
        cost: u64,
        receipt: [u8; 32],
        evidence: [u8; 32],
        evaluator: AccountAddress,
        via_voucher: bool,
    },
    Revoked {
        id: u64,
        actor: AccountAddress,
        revoked_at: Timestamp,
    },
    Closed {
        id: u64,
        released: u64,
        refunded_to_owner: bool,
    },
}

/// Version-unified decoded event for JSON export and event-sourced folding.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum DecodedEvent {
    AgentRegistered {
        agent: String,
    },
    Created {
        id: u64,
        parent: Option<u64>,
        issuer: String,
        holder: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        evaluator: Option<String>,
        scope: u32,
        budget: String,
        expires: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        claim_grace_ms: Option<u64>,
        delegable: bool,
    },
    Settled {
        id: u64,
        operation: u32,
        cost: String,
        receipt: String,
        evidence: String,
        evaluator: String,
        via_voucher: bool,
    },
    Revoked {
        id: u64,
        actor: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        revoked_at: Option<String>,
    },
    Closed {
        id: u64,
        released: String,
        refunded_to_owner: bool,
    },
}

/// Exact decimal-string representation of a mandate (safe for JavaScript/BigInt).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct MandateView {
    pub id: u64,
    pub parent: Option<u64>,
    pub issuer: String,
    pub holder: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub evaluator: Option<String>,
    pub scope: u32,
    pub budget: String,
    pub spent: String,
    pub refunded: String,
    pub allocated: String,
    pub available: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub active_children: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub open_descendants: Option<u32>,
    pub expires: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub claim_grace_ms: Option<u64>,
    pub delegable: bool,
    pub revoked: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub revoked_at: Option<String>,
    pub closed: bool,
}

pub fn format_timestamp(ts: Timestamp) -> String {
    let secs = (ts.millis / 1_000) as i64;
    let ms = (ts.millis % 1_000) as u32;
    let nanos = ms * 1_000_000;
    chrono::DateTime::from_timestamp(secs, nanos)
        .map(|dt| {
            if ms == 0 {
                dt.format("%Y-%m-%dT%H:%M:%SZ").to_string()
            } else {
                dt.format("%Y-%m-%dT%H:%M:%S%.3fZ").to_string()
            }
        })
        .unwrap_or_else(|| ts.millis.to_string())
}

impl MandateV1 {
    pub fn into_view(self, id: u64) -> MandateView {
        let available = if self.closed {
            0
        } else {
            self.budget
                .saturating_sub(self.spent)
                .saturating_sub(self.allocated)
        };
        MandateView {
            id,
            parent: self.parent,
            issuer: self.issuer.to_string(),
            holder: self.holder.to_string(),
            evaluator: None,
            scope: self.scope,
            budget: self.budget.to_string(),
            spent: self.spent.to_string(),
            refunded: "0".to_string(),
            allocated: self.allocated.to_string(),
            available: available.to_string(),
            active_children: None,
            open_descendants: None,
            expires: format_timestamp(self.expires),
            claim_grace_ms: None,
            delegable: self.delegable,
            revoked: self.revoked,
            revoked_at: None,
            closed: self.closed,
        }
    }
}

impl MandateV2 {
    pub fn into_view(self, id: u64) -> MandateView {
        let raw = self
            .budget
            .saturating_sub(self.settled)
            .saturating_sub(self.refunded)
            .saturating_sub(self.allocated);
        let available = if self.closed { 0 } else { raw };
        MandateView {
            id,
            parent: self.parent,
            issuer: self.issuer.to_string(),
            holder: self.holder.to_string(),
            evaluator: Some(self.evaluator.to_string()),
            scope: self.scope,
            budget: self.budget.to_string(),
            spent: self.settled.to_string(),
            refunded: self.refunded.to_string(),
            allocated: self.allocated.to_string(),
            available: available.to_string(),
            active_children: Some(self.active_children),
            open_descendants: Some(self.open_descendants),
            expires: format_timestamp(self.expires),
            claim_grace_ms: Some(self.claim_grace_ms),
            delegable: self.delegable,
            revoked: self.revoked_at.is_some(),
            revoked_at: self.revoked_at.map(format_timestamp),
            closed: self.closed,
        }
    }
}

pub fn decode_event(version: ProtocolVersion, raw: &[u8]) -> anyhow::Result<DecodedEvent> {
    match version {
        ProtocolVersion::V1 => {
            let ev: EventV1 =
                from_bytes(raw).map_err(|_| anyhow::anyhow!("failed to decode v1 event"))?;
            Ok(match ev {
                EventV1::AgentRegistered { agent } => DecodedEvent::AgentRegistered {
                    agent: agent.to_string(),
                },
                EventV1::Created {
                    id,
                    parent,
                    issuer,
                    holder,
                    scope,
                    budget,
                    expires,
                    delegable,
                } => DecodedEvent::Created {
                    id,
                    parent,
                    issuer: issuer.to_string(),
                    holder: holder.to_string(),
                    evaluator: None,
                    scope,
                    budget: budget.to_string(),
                    expires: format_timestamp(expires),
                    claim_grace_ms: None,
                    delegable,
                },
                EventV1::Settled {
                    id,
                    operation,
                    cost,
                    receipt,
                    evidence,
                    evaluator,
                } => DecodedEvent::Settled {
                    id,
                    operation,
                    cost: cost.to_string(),
                    receipt: hex::encode(receipt),
                    evidence: hex::encode(evidence),
                    evaluator: evaluator.to_string(),
                    via_voucher: false,
                },
                EventV1::Revoked { id, actor } => DecodedEvent::Revoked {
                    id,
                    actor: actor.to_string(),
                    revoked_at: None,
                },
                EventV1::Closed {
                    id,
                    released,
                    refunded_to_owner,
                } => DecodedEvent::Closed {
                    id,
                    released: released.to_string(),
                    refunded_to_owner,
                },
            })
        }
        ProtocolVersion::V2 => {
            let ev: EventV2 =
                from_bytes(raw).map_err(|_| anyhow::anyhow!("failed to decode v2 event"))?;
            Ok(match ev {
                EventV2::AgentRegistered { agent } => DecodedEvent::AgentRegistered {
                    agent: agent.to_string(),
                },
                EventV2::Created {
                    id,
                    parent,
                    issuer,
                    holder,
                    evaluator,
                    scope,
                    budget,
                    expires,
                    claim_grace_ms,
                    delegable,
                } => DecodedEvent::Created {
                    id,
                    parent,
                    issuer: issuer.to_string(),
                    holder: holder.to_string(),
                    evaluator: Some(evaluator.to_string()),
                    scope,
                    budget: budget.to_string(),
                    expires: format_timestamp(expires),
                    claim_grace_ms: Some(claim_grace_ms),
                    delegable,
                },
                EventV2::Settled {
                    id,
                    operation,
                    cost,
                    receipt,
                    evidence,
                    evaluator,
                    via_voucher,
                } => DecodedEvent::Settled {
                    id,
                    operation,
                    cost: cost.to_string(),
                    receipt: hex::encode(receipt),
                    evidence: hex::encode(evidence),
                    evaluator: evaluator.to_string(),
                    via_voucher,
                },
                EventV2::Revoked {
                    id,
                    actor,
                    revoked_at,
                } => DecodedEvent::Revoked {
                    id,
                    actor: actor.to_string(),
                    revoked_at: Some(format_timestamp(revoked_at)),
                },
                EventV2::Closed {
                    id,
                    released,
                    refunded_to_owner,
                } => DecodedEvent::Closed {
                    id,
                    released: released.to_string(),
                    refunded_to_owner,
                },
            })
        }
    }
}

/// Pure event-sourced fold that reconstructs the complete mandate DAG, agent
/// allowlist, used receipts, and contract balance strictly from decoded events.
#[derive(Debug, Default)]
pub struct ReplayedState {
    pub version: Option<ProtocolVersion>,
    pub agents: BTreeSet<String>,
    pub receipts: BTreeSet<String>,
    pub mandates: BTreeMap<u64, MandateView>,
    pub total_funded: u64,
    pub total_settled: u64,
    pub total_refunded: u64,
}

impl ReplayedState {
    pub fn new(version: ProtocolVersion) -> Self {
        Self {
            version: Some(version),
            ..Self::default()
        }
    }

    pub fn apply(&mut self, event: &DecodedEvent) -> anyhow::Result<()> {
        let is_v1 = matches!(self.version, Some(ProtocolVersion::V1));
        match event {
            DecodedEvent::AgentRegistered { agent } => {
                self.agents.insert(agent.clone());
            }
            DecodedEvent::Created {
                id,
                parent,
                issuer,
                holder,
                evaluator,
                scope,
                budget,
                expires,
                claim_grace_ms,
                delegable,
            } => {
                let budget_u64: u64 = budget.parse()?;
                if let Some(pid) = parent {
                    let p = self
                        .mandates
                        .get_mut(pid)
                        .ok_or_else(|| anyhow::anyhow!("missing parent {pid}"))?;
                    let alloc = p.allocated.parse::<u64>()? + budget_u64;
                    p.allocated = alloc.to_string();
                    if let Some(cnt) = p.active_children.as_mut() {
                        *cnt += 1;
                    }
                    recompute_available(p)?;
                    if !is_v1 {
                        let mut cur = *pid;
                        while let Some(up) = self.mandates.get(&cur).and_then(|m| m.parent) {
                            cur = up;
                        }
                        if let Some(root) = self.mandates.get_mut(&cur) {
                            if let Some(desc) = root.open_descendants.as_mut() {
                                *desc += 1;
                            }
                        }
                    }
                } else {
                    self.total_funded += budget_u64;
                }
                self.mandates.insert(
                    *id,
                    MandateView {
                        id: *id,
                        parent: *parent,
                        issuer: issuer.clone(),
                        holder: holder.clone(),
                        evaluator: evaluator.clone(),
                        scope: *scope,
                        budget: budget.clone(),
                        spent: "0".to_string(),
                        refunded: "0".to_string(),
                        allocated: "0".to_string(),
                        available: budget.clone(),
                        active_children: if is_v1 { None } else { Some(0) },
                        open_descendants: if is_v1 { None } else { Some(0) },
                        expires: expires.clone(),
                        claim_grace_ms: *claim_grace_ms,
                        delegable: *delegable,
                        revoked: false,
                        revoked_at: None,
                        closed: false,
                    },
                );
            }
            DecodedEvent::Settled {
                id, cost, receipt, ..
            } => {
                let cost_u64: u64 = cost.parse()?;
                let m = self
                    .mandates
                    .get_mut(id)
                    .ok_or_else(|| anyhow::anyhow!("missing mandate {id}"))?;
                let spent = m.spent.parse::<u64>()? + cost_u64;
                m.spent = spent.to_string();
                recompute_available(m)?;
                self.receipts.insert(receipt.clone());
                self.total_settled += cost_u64;
            }
            DecodedEvent::Revoked { id, revoked_at, .. } => {
                let m = self
                    .mandates
                    .get_mut(id)
                    .ok_or_else(|| anyhow::anyhow!("missing mandate {id}"))?;
                m.revoked = true;
                m.revoked_at = revoked_at.clone();
            }
            DecodedEvent::Closed {
                id,
                released,
                refunded_to_owner,
            } => {
                let released_u64: u64 = released.parse()?;
                let node = self
                    .mandates
                    .get(id)
                    .ok_or_else(|| anyhow::anyhow!("missing mandate {id}"))?
                    .clone();
                if let Some(pid) = node.parent {
                    let p = self
                        .mandates
                        .get_mut(&pid)
                        .ok_or_else(|| anyhow::anyhow!("missing parent {pid}"))?;
                    let alloc = p.allocated.parse::<u64>()? - node.budget.parse::<u64>()?;
                    let spent = p.spent.parse::<u64>()? + node.spent.parse::<u64>()?;
                    p.allocated = alloc.to_string();
                    p.spent = spent.to_string();
                    if let Some(cnt) = p.active_children.as_mut() {
                        *cnt -= 1;
                    }
                    recompute_available(p)?;
                    if !is_v1 {
                        let mut cur = pid;
                        while let Some(up) = self.mandates.get(&cur).and_then(|m| m.parent) {
                            cur = up;
                        }
                        if let Some(root) = self.mandates.get_mut(&cur) {
                            if let Some(desc) = root.open_descendants.as_mut() {
                                *desc -= 1;
                            }
                        }
                    }
                    let c = self.mandates.get_mut(id).unwrap();
                    if is_v1 {
                        c.revoked = true;
                    }
                    c.closed = true;
                    recompute_available(c)?;
                } else {
                    let r = self.mandates.get_mut(id).unwrap();
                    if is_v1 {
                        // v1 rolled root refund into `spent` and marked `revoked = true`.
                        let spent = r.spent.parse::<u64>()? + released_u64;
                        r.spent = spent.to_string();
                        r.revoked = true;
                    } else {
                        let ref_u64 = r.refunded.parse::<u64>()? + released_u64;
                        r.refunded = ref_u64.to_string();
                    }
                    r.closed = true;
                    recompute_available(r)?;
                    if *refunded_to_owner {
                        self.total_refunded += released_u64;
                    }
                }
            }
        }
        Ok(())
    }

    pub fn derived_balance(&self) -> u64 {
        self.total_funded
            .saturating_sub(self.total_settled)
            .saturating_sub(self.total_refunded)
    }
}

fn recompute_available(m: &mut MandateView) -> anyhow::Result<()> {
    // A closed child keeps its accounting remainder. That remainder is not spendable.
    let budget: u64 = m.budget.parse()?;
    let spent: u64 = m.spent.parse()?;
    let refunded: u64 = m.refunded.parse()?;
    let allocated: u64 = m.allocated.parse()?;
    let avail = if m.closed {
        0
    } else {
        budget
            .saturating_sub(spent)
            .saturating_sub(refunded)
            .saturating_sub(allocated)
    };
    m.available = avail.to_string();
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use concordium_contracts_common::to_bytes;

    fn addr(tag: u8) -> AccountAddress {
        let mut bytes = [0u8; 32];
        bytes[0] = tag;
        AccountAddress(bytes)
    }

    #[test]
    fn v1_binary_events_fold_to_exact_closed_state() {
        let owner = addr(1);
        let events = vec![
            EventV1::AgentRegistered { agent: owner },
            EventV1::Created {
                id: 1,
                parent: None,
                issuer: owner,
                holder: owner,
                scope: 3,
                budget: 100_000_000,
                expires: Timestamp::from_timestamp_millis(1_798_490_356_000),
                delegable: true,
            },
            EventV1::Created {
                id: 2,
                parent: Some(1),
                issuer: owner,
                holder: owner,
                scope: 1,
                budget: 60_000_000,
                expires: Timestamp::from_timestamp_millis(1_798_490_356_000),
                delegable: false,
            },
            EventV1::Settled {
                id: 2,
                operation: 1,
                cost: 25_000_000,
                receipt: [17u8; 32],
                evidence: [34u8; 32],
                evaluator: owner,
            },
            EventV1::Revoked {
                id: 1,
                actor: owner,
            },
            EventV1::Closed {
                id: 2,
                released: 35_000_000,
                refunded_to_owner: false,
            },
            EventV1::Closed {
                id: 1,
                released: 75_000_000,
                refunded_to_owner: true,
            },
        ];

        let mut state = ReplayedState::new(ProtocolVersion::V1);
        for ev in events {
            let raw = to_bytes(&ev);
            let decoded = decode_event(ProtocolVersion::V1, &raw).unwrap();
            state.apply(&decoded).unwrap();
        }
        assert_eq!(state.total_funded, 100_000_000);
        assert_eq!(state.total_settled, 25_000_000);
        assert_eq!(state.total_refunded, 75_000_000);
        assert_eq!(state.derived_balance(), 0);
        assert_eq!(state.mandates[&1].spent, "100000000");
        assert_eq!(state.mandates[&2].spent, "25000000");
        assert!(state.mandates[&1].closed);
        assert!(state.mandates[&2].closed);
    }

    #[test]
    fn v2_binary_events_separate_settled_and_refunded() {
        let owner = addr(1);
        let agent = addr(2);
        let eval = addr(3);
        let events = vec![
            EventV2::Created {
                id: 1,
                parent: None,
                issuer: owner,
                holder: agent,
                evaluator: eval,
                scope: 3,
                budget: 100_000_000,
                expires: Timestamp::from_timestamp_millis(1_800_000_000_000),
                claim_grace_ms: 5_000,
                delegable: true,
            },
            EventV2::Settled {
                id: 1,
                operation: 1,
                cost: 20_000_000,
                receipt: [9u8; 32],
                evidence: [8u8; 32],
                evaluator: eval,
                via_voucher: true,
            },
            EventV2::Closed {
                id: 1,
                released: 80_000_000,
                refunded_to_owner: true,
            },
        ];
        let mut state = ReplayedState::new(ProtocolVersion::V2);
        for ev in events {
            let raw = to_bytes(&ev);
            let decoded = decode_event(ProtocolVersion::V2, &raw).unwrap();
            state.apply(&decoded).unwrap();
        }
        assert_eq!(state.mandates[&1].spent, "20000000");
        assert_eq!(state.mandates[&1].refunded, "80000000");
        assert_eq!(state.mandates[&1].available, "0");
        assert_eq!(state.derived_balance(), 0);
    }

    #[test]
    fn closed_child_reports_no_spendable_balance() {
        let owner = addr(1);
        let holder = addr(2);
        let worker = addr(4);
        let eval = addr(3);
        let events = vec![
            EventV2::Created {
                id: 1,
                parent: None,
                issuer: owner,
                holder,
                evaluator: eval,
                scope: 3,
                budget: 100_000_000,
                expires: Timestamp::from_timestamp_millis(1_800_000_000_000),
                claim_grace_ms: 15_000,
                delegable: true,
            },
            EventV2::Created {
                id: 2,
                parent: Some(1),
                issuer: holder,
                holder: worker,
                evaluator: eval,
                scope: 1,
                budget: 60_000_000,
                expires: Timestamp::from_timestamp_millis(1_800_000_000_000),
                claim_grace_ms: 15_000,
                delegable: false,
            },
            EventV2::Settled {
                id: 2,
                operation: 1,
                cost: 25_000_000,
                receipt: [9u8; 32],
                evidence: [8u8; 32],
                evaluator: eval,
                via_voucher: true,
            },
            EventV2::Closed {
                id: 2,
                released: 35_000_000,
                refunded_to_owner: false,
            },
        ];
        let mut state = ReplayedState::new(ProtocolVersion::V2);
        for ev in events {
            let raw = to_bytes(&ev);
            let decoded = decode_event(ProtocolVersion::V2, &raw).unwrap();
            state.apply(&decoded).unwrap();
        }
        assert!(state.mandates[&2].closed);
        assert_eq!(state.mandates[&2].spent, "25000000");
        assert_eq!(state.mandates[&2].available, "0");
        assert_eq!(state.mandates[&1].available, "75000000");
    }

    #[test]
    fn format_timestamp_preserves_nonzero_milliseconds() {
        assert_eq!(
            format_timestamp(Timestamp::from_timestamp_millis(1_796_860_740_123)),
            "2026-12-09T23:59:00.123Z"
        );
        assert_eq!(
            format_timestamp(Timestamp::from_timestamp_millis(1_796_860_740_000)),
            "2026-12-09T23:59:00Z"
        );
    }
}
