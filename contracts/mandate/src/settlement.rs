use crate::mandate::*;
use crate::ContractError;
use concordium_std::*;

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct SettleParams {
    pub id: u64,
    pub operation: u32,
    /// microCCD paid to the mandate holder.
    pub cost: u64,
    pub receipt: [u8; 32],
    pub evidence: [u8; 32],
}

/// Pay the holder from the mandate's unreserved balance.
///
/// The evaluator account is the sender. That is the authenticated approval:
/// a parameter that merely names the evaluator is not accepted. The receipt
/// cannot be reused. A failed transfer rejects the whole call, so `spent`
/// does not increase if the holder account cannot receive CCD.
pub fn settle(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    let sender = sender_account(ctx)?;
    let params: SettleParams = ctx.parameter_cursor().get()?;
    let now = ctx.metadata().slot_time();

    ensure!(
        sender == host.state().evaluator,
        ContractError::EvaluatorRequired
    );
    let mandate = require_active(host.state(), params.id, now)?.mandate;
    ensure!(params.cost > 0, ContractError::InvalidAmount);
    ensure!(params.receipt != [0u8; 32], ContractError::InvalidReceipt);
    ensure!(params.evidence != [0u8; 32], ContractError::InvalidReceipt);
    ensure!(
        !host.state().receipts.contains(&params.receipt),
        ContractError::DuplicateReceipt
    );
    ensure!(
        scope_fits(params.operation, mandate.scope),
        ContractError::ScopeEscalation
    );
    ensure!(
        params.cost <= mandate.available()?,
        ContractError::BudgetExceeded
    );

    with_mandate(host.state_mut(), params.id, |node| {
        node.spent = node
            .spent
            .checked_add(params.cost)
            .ok_or(ContractError::Overflow)?;
        let committed = node
            .spent
            .checked_add(node.allocated)
            .ok_or(ContractError::Overflow)?;
        ensure!(committed <= node.budget, ContractError::BudgetExceeded);
        Ok(())
    })?;
    let inserted = host.state_mut().receipts.insert(params.receipt);
    ensure!(inserted, ContractError::DuplicateReceipt);

    host.invoke_transfer(&mandate.holder, Amount::from_micro_ccd(params.cost))
        .map_err(|_| ContractError::TransferFailed)?;
    log(
        logger,
        &Event::Settled {
            id: params.id,
            operation: params.operation,
            cost: params.cost,
            receipt: params.receipt,
            evidence: params.evidence,
            evaluator: sender,
        },
    )
}
