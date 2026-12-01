use crate::mandate::*;
use crate::ContractError;
use concordium_std::*;

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct CreateRootParams {
    pub holder: AccountAddress,
    pub scope: u32,
    pub expires: Timestamp,
    pub delegable: bool,
    /// Optional per-root evaluator. Defaults to the contract's `default_evaluator`.
    pub evaluator: Option<AccountAddress>,
    /// Post-revocation claim grace window in milliseconds (0..=MAX_CLAIM_GRACE_MS).
    pub claim_grace_ms: u64,
}

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct DelegateParams {
    pub parent: u64,
    pub holder: AccountAddress,
    pub scope: u32,
    pub budget: u64,
    pub expires: Timestamp,
    pub delegable: bool,
    /// Optional confirmation of the parent mandate's evaluator.
    /// Mandatory inheritance: any `Some(ev)` must alias `parent.evaluator`.
    pub evaluator: Option<AccountAddress>,
    /// Post-revocation claim grace window in milliseconds (<= parent.claim_grace_ms).
    pub claim_grace_ms: u64,
}

pub fn register_agent(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    let sender = sender_account(ctx)?;
    ensure!(sender.is_alias(&host.state().owner), ContractError::OwnerRequired);
    let agent: AccountAddress = ctx.parameter_cursor().get()?;
    let canonical = canonical_account(agent);
    let inserted = host.state_mut().agents.insert(canonical);
    ensure!(inserted, ContractError::AlreadyRegistered);
    log(logger, &Event::AgentRegistered { agent: canonical })
}

pub fn create_root(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    amount: Amount,
    logger: &mut Logger,
) -> Result<u64, ContractError> {
    let sender = sender_account(ctx)?;
    let params: CreateRootParams = ctx.parameter_cursor().get()?;
    let now = ctx.metadata().slot_time();
    let budget = amount.micro_ccd();

    ensure!(sender.is_alias(&host.state().owner), ContractError::OwnerRequired);
    ensure!(budget > 0, ContractError::InvalidAmount);
    ensure!(budget >= MIN_MANDATE_BUDGET, ContractError::BelowMinimumBudget);
    ensure!(
        host.state().agents.contains(&canonical_account(params.holder)),
        ContractError::UnknownAgent
    );
    ensure!(params.scope != 0, ContractError::InvalidScope);
    ensure!(params.expires > now, ContractError::InvalidExpiration);
    ensure!(
        params.claim_grace_ms <= MAX_CLAIM_GRACE_MS,
        ContractError::InvalidClaimGrace
    );

    let evaluator = params.evaluator.unwrap_or(host.state().default_evaluator);
    let id = host.state().next_id;
    let state = host.state_mut();
    state.next_id = id.checked_add(1).ok_or(ContractError::Overflow)?;
    state.total_funded = state
        .total_funded
        .checked_add(budget)
        .ok_or(ContractError::Overflow)?;
    let _ = state.mandates.insert(
        id,
        Mandate {
            parent: None,
            issuer: sender,
            holder: params.holder,
            evaluator,
            scope: params.scope,
            budget,
            settled: 0,
            refunded: 0,
            allocated: 0,
            active_children: 0,
            open_descendants: 0,
            expires: params.expires,
            claim_grace_ms: params.claim_grace_ms,
            revoked_at: None,
            delegable: params.delegable,
            closed: false,
        },
    );
    log(
        logger,
        &Event::Created {
            id,
            parent: None,
            issuer: sender,
            holder: params.holder,
            evaluator,
            scope: params.scope,
            budget,
            expires: params.expires,
            claim_grace_ms: params.claim_grace_ms,
            delegable: params.delegable,
        },
    )?;
    Ok(id)
}

pub fn delegate(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<u64, ContractError> {
    let sender = sender_account(ctx)?;
    let params: DelegateParams = ctx.parameter_cursor().get()?;
    let now = ctx.metadata().slot_time();
    let parent = require_delegation_active(host.state(), params.parent, now)?;

    ensure!(sender.is_alias(&parent.mandate.holder), ContractError::Unauthorized);
    ensure!(parent.mandate.delegable, ContractError::DelegationDisabled);
    ensure!(parent.depth < MAX_DEPTH, ContractError::DepthExceeded);
    ensure!(
        parent.mandate.active_children < MAX_CHILDREN_PER_MANDATE,
        ContractError::ChildrenLimitExceeded
    );
    let root = load(host.state(), parent.root_id)?;
    ensure!(
        root.open_descendants < MAX_OPEN_DESCENDANTS_PER_ROOT,
        ContractError::ChildrenLimitExceeded
    );
    ensure!(
        host.state().agents.contains(&canonical_account(params.holder)),
        ContractError::UnknownAgent
    );
    ensure!(
        scope_fits(params.scope, parent.mandate.scope),
        ContractError::ScopeEscalation
    );
    ensure!(params.expires > now, ContractError::InvalidExpiration);
    ensure!(
        params.expires <= parent.mandate.expires,
        ContractError::ExpirationEscalation
    );
    ensure!(
        params.claim_grace_ms <= parent.mandate.claim_grace_ms,
        ContractError::InvalidClaimGrace
    );
    ensure!(params.budget > 0, ContractError::InvalidAmount);
    ensure!(
        params.budget >= MIN_MANDATE_BUDGET,
        ContractError::BelowMinimumBudget
    );
    ensure!(
        params.budget <= parent.mandate.available()?,
        ContractError::BudgetExceeded
    );
    let evaluator = match params.evaluator {
        Some(ev) => {
            ensure!(
                ev.is_alias(&parent.mandate.evaluator),
                ContractError::Unauthorized
            );
            parent.mandate.evaluator
        }
        None => parent.mandate.evaluator,
    };

    with_mandate(host.state_mut(), params.parent, |node| {
        node.active_children = node
            .active_children
            .checked_add(1)
            .ok_or(ContractError::Overflow)?;
        ensure!(
            node.active_children <= MAX_CHILDREN_PER_MANDATE,
            ContractError::ChildrenLimitExceeded
        );
        node.allocated = node
            .allocated
            .checked_add(params.budget)
            .ok_or(ContractError::Overflow)?;
        let committed = node
            .settled
            .checked_add(node.refunded)
            .and_then(|v| v.checked_add(node.allocated))
            .ok_or(ContractError::Overflow)?;
        ensure!(committed <= node.budget, ContractError::BudgetExceeded);
        Ok(())
    })?;
    with_mandate(host.state_mut(), parent.root_id, |r| {
        r.open_descendants = r
            .open_descendants
            .checked_add(1)
            .ok_or(ContractError::Overflow)?;
        ensure!(
            r.open_descendants <= MAX_OPEN_DESCENDANTS_PER_ROOT,
            ContractError::ChildrenLimitExceeded
        );
        Ok(())
    })?;

    let id = host.state().next_id;
    host.state_mut().next_id = id.checked_add(1).ok_or(ContractError::Overflow)?;
    let _ = host.state_mut().mandates.insert(
        id,
        Mandate {
            parent: Some(params.parent),
            issuer: sender,
            holder: params.holder,
            evaluator,
            scope: params.scope,
            budget: params.budget,
            settled: 0,
            refunded: 0,
            allocated: 0,
            active_children: 0,
            open_descendants: 0,
            expires: params.expires,
            claim_grace_ms: params.claim_grace_ms,
            revoked_at: None,
            delegable: params.delegable,
            closed: false,
        },
    );
    log(
        logger,
        &Event::Created {
            id,
            parent: Some(params.parent),
            issuer: sender,
            holder: params.holder,
            evaluator,
            scope: params.scope,
            budget: params.budget,
            expires: params.expires,
            claim_grace_ms: params.claim_grace_ms,
            delegable: params.delegable,
        },
    )?;
    Ok(id)
}

pub fn revoke(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    let sender = sender_account(ctx)?;
    let id: u64 = ctx.parameter_cursor().get()?;
    let now = ctx.metadata().slot_time();
    let node = load(host.state(), id)?;
    ensure!(
        sender.is_alias(&host.state().owner) || sender.is_alias(&node.issuer),
        ContractError::Unauthorized
    );
    ensure!(
        node.revoked_at.is_none() && !node.closed,
        ContractError::AlreadyRevoked
    );
    with_mandate(host.state_mut(), id, |node| {
        node.revoked_at = Some(now);
        Ok(())
    })?;
    log(
        logger,
        &Event::Revoked {
            id,
            actor: sender,
            revoked_at: now,
        },
    )
}

pub fn close(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    let sender = sender_account(ctx)?;
    let id: u64 = ctx.parameter_cursor().get()?;
    let now = ctx.metadata().slot_time();
    let node = load(host.state(), id)?;
    let owner = host.state().owner;

    ensure!(
        sender.is_alias(&owner) || sender.is_alias(&node.issuer),
        ContractError::Unauthorized
    );
    ensure!(!node.closed, ContractError::AlreadyRevoked);
    ensure!(
        node.allocated == 0 && node.active_children == 0,
        ContractError::ChildrenOutstanding
    );
    let (closable, root_id) = chain_close_status(host.state(), id, now)?;
    ensure!(closable, ContractError::NotClosable);

    let released = node.available()?;
    if let Some(parent_id) = node.parent {
        // The child's whole budget was reserved on the parent. Roll the part
        // that already left the contract into the parent's `settled`, and
        // return the rest to the parent's available balance. No CCD moves.
        with_mandate(host.state_mut(), parent_id, |parent| {
            ensure!(!parent.closed, ContractError::Inactive);
            parent.active_children = parent
                .active_children
                .checked_sub(1)
                .ok_or(ContractError::Overflow)?;
            parent.allocated = parent
                .allocated
                .checked_sub(node.budget)
                .ok_or(ContractError::Overflow)?;
            parent.settled = parent
                .settled
                .checked_add(node.settled)
                .ok_or(ContractError::Overflow)?;
            let committed = parent
                .settled
                .checked_add(parent.refunded)
                .and_then(|v| v.checked_add(parent.allocated))
                .ok_or(ContractError::Overflow)?;
            ensure!(committed <= parent.budget, ContractError::BudgetExceeded);
            Ok(())
        })?;
        with_mandate(host.state_mut(), root_id, |r| {
            r.open_descendants = r
                .open_descendants
                .checked_sub(1)
                .ok_or(ContractError::Overflow)?;
            Ok(())
        })?;
        with_mandate(host.state_mut(), id, |child| {
            child.closed = true;
            Ok(())
        })?;
        log(
            logger,
            &Event::Closed {
                id,
                released,
                refunded_to_owner: false,
            },
        )
    } else {
        ensure!(node.open_descendants == 0, ContractError::ChildrenOutstanding);
        with_mandate(host.state_mut(), id, |root| {
            root.refunded = root
                .refunded
                .checked_add(released)
                .ok_or(ContractError::Overflow)?;
            let committed = root
                .settled
                .checked_add(root.refunded)
                .and_then(|v| v.checked_add(root.allocated))
                .ok_or(ContractError::Overflow)?;
            ensure!(committed <= root.budget, ContractError::BudgetExceeded);
            root.closed = true;
            Ok(())
        })?;
        host.state_mut().total_refunded = host
            .state()
            .total_refunded
            .checked_add(released)
            .ok_or(ContractError::Overflow)?;
        if released > 0 {
            host.invoke_transfer(&owner, Amount::from_micro_ccd(released))
                .map_err(|_| ContractError::TransferFailed)?;
        }
        log(
            logger,
            &Event::Closed {
                id,
                released,
                refunded_to_owner: true,
            },
        )
    }
}
