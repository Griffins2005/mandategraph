use crate::ContractError;
use concordium_std::*;

/// Longest parent chain, counting the node itself. Root depth is 1.
pub const MAX_DEPTH: u8 = 8;

/// Maximum open direct children per mandate.
pub const MAX_CHILDREN_PER_MANDATE: u16 = 32;

/// Maximum total open descendants across an entire root mandate tree.
/// Bounds worst-case full-tree reclamation by the owner across all depths (<= 8)
/// to defeat multi-level fan-out refund griefing.
pub const MAX_OPEN_DESCENDANTS_PER_ROOT: u32 = 128;

/// Minimum budget for any root or child mandate (0.001 CCD).
pub const MIN_MANDATE_BUDGET: u64 = 1_000;

/// Maximum post-revocation claim grace window (24 hours).
pub const MAX_CLAIM_GRACE_MS: u64 = 86_400_000;

pub const SCOPE_READ: u32 = 1 << 0;
pub const SCOPE_ANALYZE: u32 = 1 << 1;

/// Canonicalize any Concordium account alias (bytes 29..32) to its base 29-byte
/// identity so the 2^24 aliases of one account cannot bypass allowlist uniqueness
/// or role authorization checks.
pub(crate) fn canonical_account(addr: AccountAddress) -> AccountAddress {
    addr.get_alias(0).unwrap_or(addr)
}

/// One funded authority node.
///
/// `budget`, `settled`, `refunded`, and `allocated` are integer microCCD.
/// A child does not bring its own CCD: its `budget` is added to the parent's
/// `allocated` at creation. `settled` tracks actual payouts to workers;
/// `refunded` tracks CCD returned to the owner when a root closes.
/// `settled + refunded + allocated <= budget` holds on every mutation.
/// On root mandates (`parent == None`), `open_descendants` tracks all open
/// descendants at every depth beneath the root (`<= MAX_OPEN_DESCENDANTS_PER_ROOT`).
#[derive(Debug, Serial, Deserial, Clone, Copy, SchemaType, PartialEq, Eq)]
pub struct Mandate {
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

impl Mandate {
    /// Unreserved, unpaid, unrefunded balance. This is the only portion a new
    /// child or a settlement may consume.
    pub fn available(self) -> Result<u64, ContractError> {
        self.budget
            .checked_sub(self.settled)
            .and_then(|rest| rest.checked_sub(self.refunded))
            .and_then(|rest| rest.checked_sub(self.allocated))
            .ok_or(ContractError::Overflow)
    }
}

#[derive(Serial, DeserialWithState)]
pub struct State {
    pub owner: AccountAddress,
    pub default_evaluator: AccountAddress,
    /// Immutable network discriminator bound into every `SettlementVoucher`
    /// (e.g. 1 = mainnet, 2 = testnet, 0 = local) to prevent cross-network replay.
    pub network_id: u64,
    /// Next id to assign. Starts at 1. Ids are never reused.
    pub next_id: u64,
    pub total_funded: u64,
    pub total_settled: u64,
    pub total_refunded: u64,
    pub mandates: StateMap<u64, Mandate>,
    pub agents: StateSet<AccountAddress>,
    pub receipts: StateSet<[u8; 32]>,
}

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct InitParams {
    pub evaluator: AccountAddress,
    /// Network discriminator (1 = mainnet, 2 = testnet, 0 = local).
    pub network_id: u64,
}

/// Global conservation summary returned by `getTotals`.
#[derive(Debug, Serial, Deserial, Clone, Copy, SchemaType, PartialEq, Eq)]
pub struct Totals {
    pub owner: AccountAddress,
    pub default_evaluator: AccountAddress,
    pub network_id: u64,
    pub mandate_count: u64,
    pub total_funded: u64,
    pub total_settled: u64,
    pub total_refunded: u64,
    pub balance: u64,
}

#[derive(Debug, Serial, Deserial, SchemaType, PartialEq, Eq)]
pub enum Event {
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
        /// microCCD returned to the parent reservation, or refunded to the owner.
        released: u64,
        refunded_to_owner: bool,
    },
}

pub(crate) struct Active {
    pub mandate: Mandate,
    pub depth: u8,
    pub root_id: u64,
}

pub(crate) fn sender_account(ctx: &ReceiveContext) -> Result<AccountAddress, ContractError> {
    match ctx.sender() {
        Address::Account(account) => Ok(account),
        Address::Contract(_) => Err(ContractError::ContractSender),
    }
}

pub(crate) fn load(state: &State, id: u64) -> Result<Mandate, ContractError> {
    state
        .mandates
        .get(&id)
        .map(|node| *node)
        .ok_or(ContractError::UnknownMandate)
}

pub(crate) fn with_mandate(
    state: &mut State,
    id: u64,
    update: impl FnOnce(&mut Mandate) -> Result<(), ContractError>,
) -> Result<(), ContractError> {
    let mut node = state
        .mandates
        .get_mut(&id)
        .ok_or(ContractError::UnknownMandate)?;
    update(&mut node)
}

/// True when `node` cannot settle at `now` because it is closed, expired, or
/// revoked past its `claim_grace_ms` window.
pub(crate) fn settlement_ended(node: &Mandate, now: Timestamp) -> bool {
    if node.closed || node.expires <= now {
        return true;
    }
    if let Some(revoked_at) = node.revoked_at {
        let grace_end = revoked_at.millis.saturating_add(node.claim_grace_ms);
        if now.millis >= grace_end {
            return true;
        }
    }
    false
}

/// Walk to the root for delegation. Every node on the path must be open,
/// strictly unrevoked, and unexpired. Revocation halts new delegation immediately.
pub(crate) fn require_delegation_active(
    state: &State,
    id: u64,
    now: Timestamp,
) -> Result<Active, ContractError> {
    let mut current = id;
    let mut depth = 0u8;
    loop {
        let node = load(state, current)?;
        if node.closed || node.revoked_at.is_some() || node.expires <= now {
            return Err(ContractError::Inactive);
        }
        depth = depth.checked_add(1).ok_or(ContractError::DepthExceeded)?;
        if depth > MAX_DEPTH {
            return Err(ContractError::DepthExceeded);
        }
        match node.parent {
            Some(parent) => current = parent,
            None => {
                return Ok(Active {
                    mandate: load(state, id)?,
                    depth,
                    root_id: current,
                });
            }
        }
    }
}

/// Walk to the root for settlement. Every node on the path must be open,
/// unexpired, and if revoked, still within its bounded `claim_grace_ms` window.
pub(crate) fn require_settlement_active(
    state: &State,
    id: u64,
    now: Timestamp,
) -> Result<Active, ContractError> {
    let mut current = id;
    let mut depth = 0u8;
    loop {
        let node = load(state, current)?;
        if settlement_ended(&node, now) {
            return Err(ContractError::Inactive);
        }
        depth = depth.checked_add(1).ok_or(ContractError::DepthExceeded)?;
        if depth > MAX_DEPTH {
            return Err(ContractError::DepthExceeded);
        }
        match node.parent {
            Some(parent) => current = parent,
            None => {
                return Ok(Active {
                    mandate: load(state, id)?,
                    depth,
                    root_id: current,
                });
            }
        }
    }
}

/// Returns `(ended, root_id)` where `ended` is true iff the settlement window has
/// closed on this mandate or any ancestor. Exact negation of `require_settlement_active`.
pub(crate) fn chain_close_status(
    state: &State,
    id: u64,
    now: Timestamp,
) -> Result<(bool, u64), ContractError> {
    let mut current = id;
    let mut depth = 0u8;
    let mut ended = false;
    loop {
        let node = load(state, current)?;
        if settlement_ended(&node, now) {
            ended = true;
        }
        depth = depth.checked_add(1).ok_or(ContractError::DepthExceeded)?;
        if depth > MAX_DEPTH {
            return Err(ContractError::DepthExceeded);
        }
        match node.parent {
            Some(parent) => current = parent,
            None => return Ok((ended, current)),
        }
    }
}

pub(crate) fn log(logger: &mut Logger, event: &Event) -> Result<(), ContractError> {
    logger.log(event).map_err(|_| ContractError::LogFailed)
}

pub(crate) fn scope_fits(child: u32, parent: u32) -> bool {
    child != 0 && child & parent == child
}
