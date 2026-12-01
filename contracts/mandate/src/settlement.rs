use crate::mandate::*;
use crate::ContractError;
use concordium_std::*;

/// Domain prefix prepended to every signed settlement voucher payload.
pub const VOUCHER_DOMAIN: &[u8; 16] = b"MANDATEGRAPH:V2\0";

#[derive(Debug, Serial, Deserial, Clone, SchemaType)]
pub struct SettleParams {
    pub id: u64,
    pub operation: u32,
    /// microCCD paid to the mandate holder.
    pub cost: u64,
    pub receipt: [u8; 32],
    pub evidence: [u8; 32],
}

/// Off-chain evaluator attestation bound to a specific network, contract
/// instance, mandate, operation, cost, unique receipt, evidence hash, and claim deadline.
#[derive(Debug, Serial, Deserial, Clone, Copy, SchemaType, PartialEq, Eq)]
pub struct SettlementVoucher {
    pub network_id: u64,
    pub contract: ContractAddress,
    pub mandate_id: u64,
    pub operation: u32,
    pub cost: u64,
    pub receipt: [u8; 32],
    pub evidence: [u8; 32],
    pub claim_deadline: Timestamp,
}

impl SettlementVoucher {
    /// Canonical domain-separated bytes signed by the mandate's evaluator account (132 bytes).
    pub fn signing_bytes(&self) -> Vec<u8> {
        let mut bytes = Vec::with_capacity(16 + 8 + 16 + 8 + 4 + 8 + 32 + 32 + 8);
        bytes.extend_from_slice(VOUCHER_DOMAIN);
        self.serial(&mut bytes).expect("serializing voucher into Vec");
        bytes
    }
}

#[derive(Debug, Serial, Deserial, SchemaType)]
pub struct SettleWithVoucherParams {
    pub voucher: SettlementVoucher,
    pub signatures: AccountSignatures,
}

struct SettlementRequest {
    id: u64,
    operation: u32,
    cost: u64,
    receipt: [u8; 32],
    evidence: [u8; 32],
    via_voucher: bool,
}

fn apply_settlement(
    host: &mut Host<State>,
    logger: &mut Logger,
    mandate: Mandate,
    req: SettlementRequest,
) -> Result<(), ContractError> {
    ensure!(req.cost > 0, ContractError::InvalidAmount);
    ensure!(req.receipt != [0u8; 32], ContractError::InvalidReceipt);
    ensure!(req.evidence != [0u8; 32], ContractError::InvalidReceipt);
    ensure!(
        !host.state().receipts.contains(&req.receipt),
        ContractError::DuplicateReceipt
    );
    ensure!(
        scope_fits(req.operation, mandate.scope),
        ContractError::ScopeEscalation
    );
    ensure!(
        req.cost <= mandate.available()?,
        ContractError::BudgetExceeded
    );

    with_mandate(host.state_mut(), req.id, |node| {
        node.settled = node
            .settled
            .checked_add(req.cost)
            .ok_or(ContractError::Overflow)?;
        let committed = node
            .settled
            .checked_add(node.refunded)
            .and_then(|v| v.checked_add(node.allocated))
            .ok_or(ContractError::Overflow)?;
        ensure!(committed <= node.budget, ContractError::BudgetExceeded);
        Ok(())
    })?;
    let inserted = host.state_mut().receipts.insert(req.receipt);
    ensure!(inserted, ContractError::DuplicateReceipt);
    host.state_mut().total_settled = host
        .state()
        .total_settled
        .checked_add(req.cost)
        .ok_or(ContractError::Overflow)?;

    host.invoke_transfer(&mandate.holder, Amount::from_micro_ccd(req.cost))
        .map_err(|_| ContractError::TransferFailed)?;
    log(
        logger,
        &Event::Settled {
            id: req.id,
            operation: req.operation,
            cost: req.cost,
            receipt: req.receipt,
            evidence: req.evidence,
            evaluator: mandate.evaluator,
            via_voucher: req.via_voucher,
        },
    )
}

/// Pay the holder from the mandate's unreserved balance.
///
/// The mandate's evaluator account is the sender. Settlement remains permitted
/// inside the bounded `claim_grace_ms` window after a revocation so earned work
/// cannot be rug-pulled by a front-run `revoke`.
pub fn settle(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    let sender = sender_account(ctx)?;
    let params: SettleParams = ctx.parameter_cursor().get()?;
    let now = ctx.metadata().slot_time();

    let mandate = require_settlement_active(host.state(), params.id, now)?.mandate;
    ensure!(
        sender.is_alias(&mandate.evaluator),
        ContractError::EvaluatorRequired
    );

    apply_settlement(
        host,
        logger,
        mandate,
        SettlementRequest {
            id: params.id,
            operation: params.operation,
            cost: params.cost,
            receipt: params.receipt,
            evidence: params.evidence,
            via_voucher: false,
        },
    )
}

/// Pay the holder using an off-chain settlement voucher signed by the mandate's
/// evaluator account and verified via `host.check_account_signature`.
///
/// Either the mandate holder (paying their own gas) or the evaluator may submit
/// the voucher. Cross-contract replay is blocked by binding `voucher.contract`
/// to `ctx.self_address()`.
pub fn settle_with_voucher(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    let sender = sender_account(ctx)?;
    let params: SettleWithVoucherParams = ctx.parameter_cursor().get()?;
    let now = ctx.metadata().slot_time();
    let voucher = params.voucher;

    ensure!(
        voucher.network_id == host.state().network_id,
        ContractError::InvalidVoucher
    );
    ensure!(
        voucher.contract == ctx.self_address(),
        ContractError::InvalidVoucher
    );
    ensure!(now <= voucher.claim_deadline, ContractError::VoucherExpired);

    let mandate = require_settlement_active(host.state(), voucher.mandate_id, now)?.mandate;
    ensure!(
        sender.is_alias(&mandate.holder) || sender.is_alias(&mandate.evaluator),
        ContractError::Unauthorized
    );

    let payload = voucher.signing_bytes();
    let valid = host
        .check_account_signature(mandate.evaluator, &params.signatures, &payload)
        .map_err(|_| ContractError::InvalidSignature)?;
    ensure!(valid, ContractError::InvalidSignature);

    apply_settlement(
        host,
        logger,
        mandate,
        SettlementRequest {
            id: voucher.mandate_id,
            operation: voucher.operation,
            cost: voucher.cost,
            receipt: voucher.receipt,
            evidence: voucher.evidence,
            via_voucher: true,
        },
    )
}
