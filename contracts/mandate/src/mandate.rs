use crate::ContractError;
use concordium_std::*;

/// Longest parent chain, counting the node itself. Root depth is 1.
pub const MAX_DEPTH: u8 = 8;

pub const SCOPE_READ: u32 = 1 << 0;
pub const SCOPE_ANALYZE: u32 = 1 << 1;

/// One funded authority node.
///
/// `budget`, `spent`, and `allocated` are microCCD. A child does not bring its
/// own CCD: its `budget` is added to the parent's `allocated` at creation.
/// `spent + allocated <= budget` is checked on every mutation.
#[derive(Debug, Serial, Deserial, Clone, Copy, SchemaType, PartialEq, Eq)]
pub struct Mandate {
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

impl Mandate {
    /// Unreserved, unpaid balance. This is the only portion a new child or a
    /// settlement may consume.
    pub fn available(self) -> Result<u64, ContractError> {
        self.budget
            .checked_sub(self.spent)
            .and_then(|rest| rest.checked_sub(self.allocated))
            .ok_or(ContractError::Overflow)
    }
}

#[derive(Serial, DeserialWithState)]
pub struct State {
    pub owner: AccountAddress,
    pub evaluator: AccountAddress,
    /// Next id to assign. Starts at 1. Ids are never reused.
    pub next_id: u64,
    pub mandates: StateMap<u64, Mandate>,
    pub agents: StateSet<AccountAddress>,
    pub receipts: StateSet<[u8; 32]>,
}

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct InitParams {
    pub evaluator: AccountAddress,
}

#[derive(Debug, Serial, SchemaType)]
pub enum Event {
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
        /// microCCD returned to the parent reservation, or refunded to the owner.
        released: u64,
        refunded_to_owner: bool,
    },
}

pub(crate) struct Active {
    pub mandate: Mandate,
    pub depth: u8,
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
    update(&mut *node)
}

/// Walk to the root. Every node on the path must be open and unexpired.
/// The returned depth counts this node and its ancestors.
pub(crate) fn require_active(
    state: &State,
    id: u64,
    now: Timestamp,
) -> Result<Active, ContractError> {
    let mut current = id;
    let mut depth = 0u8;
    loop {
        let node = load(state, current)?;
        if node.closed || node.revoked || node.expires <= now {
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
                });
            }
        }
    }
}

/// True when this mandate or an ancestor is revoked, closed, or expired.
pub(crate) fn chain_is_inactive(
    state: &State,
    id: u64,
    now: Timestamp,
) -> Result<bool, ContractError> {
    let mut current = id;
    let mut depth = 0u8;
    let mut inactive = false;
    loop {
        let node = load(state, current)?;
        if node.closed || node.revoked || node.expires <= now {
            inactive = true;
        }
        depth = depth.checked_add(1).ok_or(ContractError::DepthExceeded)?;
        if depth > MAX_DEPTH {
            return Err(ContractError::DepthExceeded);
        }
        match node.parent {
            Some(parent) => current = parent,
            None => return Ok(inactive),
        }
    }
}

pub(crate) fn log(logger: &mut Logger, event: &Event) -> Result<(), ContractError> {
    logger.log(event).map_err(|_| ContractError::LogFailed)
}

pub(crate) fn scope_fits(child: u32, parent: u32) -> bool {
    child != 0 && child & parent == child
}
