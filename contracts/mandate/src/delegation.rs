use crate::mandate::*;
use crate::ContractError;
use concordium_std::*;

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct CreateRootParams {
    pub holder: AccountAddress,
    pub scope: u32,
    pub expires: Timestamp,
    pub delegable: bool,
}

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct DelegateParams {
    pub parent: u64,
    pub holder: AccountAddress,
    pub scope: u32,
    pub budget: u64,
    pub expires: Timestamp,
    pub delegable: bool,
}

pub fn register_agent(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    let sender = sender_account(ctx)?;
    ensure!(sender == host.state().owner, ContractError::OwnerRequired);
    let agent: AccountAddress = ctx.parameter_cursor().get()?;
    let inserted = host.state_mut().agents.insert(agent);
    ensure!(inserted, ContractError::AlreadyRegistered);
    log(logger, &Event::AgentRegistered { agent })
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

    ensure!(sender == host.state().owner, ContractError::OwnerRequired);
    ensure!(budget > 0, ContractError::InvalidAmount);
    ensure!(
        host.state().agents.contains(&params.holder),
        ContractError::UnknownAgent
    );
    ensure!(params.scope != 0, ContractError::InvalidScope);
    ensure!(params.expires > now, ContractError::InvalidExpiration);

    let id = host.state().next_id;
    host.state_mut().next_id = id.checked_add(1).ok_or(ContractError::Overflow)?;
    let _ = host.state_mut().mandates.insert(
        id,
        Mandate {
            parent: None,
            issuer: sender,
            holder: params.holder,
            scope: params.scope,
            budget,
            spent: 0,
            allocated: 0,
            expires: params.expires,
            delegable: params.delegable,
            revoked: false,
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
            scope: params.scope,
            budget,
            expires: params.expires,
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
    let parent = require_active(host.state(), params.parent, now)?;

    ensure!(sender == parent.mandate.holder, ContractError::Unauthorized);
    ensure!(parent.mandate.delegable, ContractError::DelegationDisabled);
    ensure!(parent.depth < MAX_DEPTH, ContractError::DepthExceeded);
    ensure!(
        host.state().agents.contains(&params.holder),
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
    ensure!(params.budget > 0, ContractError::InvalidAmount);
    ensure!(
        params.budget <= parent.mandate.available()?,
        ContractError::BudgetExceeded
    );

    with_mandate(host.state_mut(), params.parent, |node| {
        node.allocated = node
            .allocated
            .checked_add(params.budget)
            .ok_or(ContractError::Overflow)?;
        let committed = node
            .spent
            .checked_add(node.allocated)
            .ok_or(ContractError::Overflow)?;
        ensure!(committed <= node.budget, ContractError::BudgetExceeded);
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
            scope: params.scope,
            budget: params.budget,
            spent: 0,
            allocated: 0,
            expires: params.expires,
            delegable: params.delegable,
            revoked: false,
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
            scope: params.scope,
            budget: params.budget,
            expires: params.expires,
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
    let node = load(host.state(), id)?;
    ensure!(
        sender == host.state().owner || sender == node.issuer,
        ContractError::Unauthorized
    );
    ensure!(!node.revoked && !node.closed, ContractError::AlreadyRevoked);
    with_mandate(host.state_mut(), id, |node| {
        node.revoked = true;
        Ok(())
    })?;
    log(logger, &Event::Revoked { id, actor: sender })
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
        sender == owner || sender == node.issuer,
        ContractError::Unauthorized
    );
    ensure!(!node.closed, ContractError::AlreadyRevoked);
    ensure!(node.allocated == 0, ContractError::ChildrenOutstanding);
    ensure!(
        chain_is_inactive(host.state(), id, now)?,
        ContractError::NotClosable
    );

    let released = node.available()?;
    if let Some(parent_id) = node.parent {
        // The child's whole budget was reserved on the parent. Roll the part
        // that already left the contract into the parent's spent, and return
        // the rest to the parent's available balance. No CCD moves: it was
        // the parent's CCD the whole time.
        with_mandate(host.state_mut(), parent_id, |parent| {
            ensure!(!parent.closed, ContractError::Inactive);
            parent.allocated = parent
                .allocated
                .checked_sub(node.budget)
                .ok_or(ContractError::Overflow)?;
            parent.spent = parent
                .spent
                .checked_add(node.spent)
                .ok_or(ContractError::Overflow)?;
            let committed = parent
                .spent
                .checked_add(parent.allocated)
                .ok_or(ContractError::Overflow)?;
            ensure!(committed <= parent.budget, ContractError::BudgetExceeded);
            Ok(())
        })?;
        with_mandate(host.state_mut(), id, |child| {
            child.revoked = true;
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
        with_mandate(host.state_mut(), id, |root| {
            root.spent = root
                .spent
                .checked_add(released)
                .ok_or(ContractError::Overflow)?;
            root.revoked = true;
            root.closed = true;
            Ok(())
        })?;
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
