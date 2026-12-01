//! On-chain mandate registry (v2).
//!
//! A root mandate is funded by the CCD sent with `createRoot`. Delegating
//! inserts a child and increases the parent's `allocated` and `active_children`
//! counters without accepting CCD. Settlement transfers CCD to the holder and
//! increases `settled`; closing a root returns the unused remainder to the
//! owner and increases `refunded`.
//!
//! Global conservation holds after every mutation:
//! `contract_balance == total_funded - total_settled - total_refunded`
//! and on every mandate `settled + refunded + allocated <= budget`.
//!
//! Revocation halts new delegation immediately while honoring an explicit
//! bounded `claim_grace_ms` window for already-earned settlements. Settlements
//! may be submitted directly by the mandate's evaluator (`settle`) or claimed
//! by the holder with a domain-separated evaluator voucher verified natively
//! via `host.check_account_signature` (`settleWithVoucher`).
#![no_std]

use concordium_std::*;

mod delegation;
mod errors;
mod mandate;
mod settlement;

pub use delegation::{CreateRootParams, DelegateParams};
pub use errors::ContractError;
pub use mandate::{
    Event, InitParams, Mandate, Totals, MAX_CHILDREN_PER_MANDATE, MAX_CLAIM_GRACE_MS, MAX_DEPTH,
    MAX_OPEN_DESCENDANTS_PER_ROOT, MIN_MANDATE_BUDGET, SCOPE_ANALYZE, SCOPE_READ,
};
pub use settlement::{SettleParams, SettleWithVoucherParams, SettlementVoucher, VOUCHER_DOMAIN};

use mandate::State;

#[init(
    contract = "mandate",
    parameter = "InitParams",
    error = "ContractError",
    event = "Event"
)]
fn init(ctx: &InitContext, state_builder: &mut StateBuilder) -> Result<State, ContractError> {
    let params: InitParams = ctx.parameter_cursor().get()?;
    Ok(State {
        owner: ctx.init_origin(),
        default_evaluator: params.evaluator,
        network_id: params.network_id,
        next_id: 1,
        total_funded: 0,
        total_settled: 0,
        total_refunded: 0,
        mandates: state_builder.new_map(),
        agents: state_builder.new_set(),
        receipts: state_builder.new_set(),
    })
}

#[receive(
    contract = "mandate",
    name = "registerAgent",
    mutable,
    enable_logger,
    parameter = "AccountAddress",
    error = "ContractError"
)]
fn register_agent(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    delegation::register_agent(ctx, host, logger)
}

#[receive(
    contract = "mandate",
    name = "createRoot",
    mutable,
    payable,
    enable_logger,
    parameter = "CreateRootParams",
    error = "ContractError",
    return_value = "u64"
)]
fn create_root(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    amount: Amount,
    logger: &mut Logger,
) -> Result<u64, ContractError> {
    delegation::create_root(ctx, host, amount, logger)
}

#[receive(
    contract = "mandate",
    name = "delegate",
    mutable,
    enable_logger,
    parameter = "DelegateParams",
    error = "ContractError",
    return_value = "u64"
)]
fn delegate(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<u64, ContractError> {
    delegation::delegate(ctx, host, logger)
}

#[receive(
    contract = "mandate",
    name = "settle",
    mutable,
    enable_logger,
    parameter = "SettleParams",
    error = "ContractError"
)]
fn settle(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    settlement::settle(ctx, host, logger)
}

#[receive(
    contract = "mandate",
    name = "settleWithVoucher",
    mutable,
    enable_logger,
    parameter = "SettleWithVoucherParams",
    error = "ContractError"
)]
fn settle_with_voucher(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    settlement::settle_with_voucher(ctx, host, logger)
}

#[receive(
    contract = "mandate",
    name = "revoke",
    mutable,
    enable_logger,
    parameter = "u64",
    error = "ContractError"
)]
fn revoke(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    delegation::revoke(ctx, host, logger)
}

#[receive(
    contract = "mandate",
    name = "close",
    mutable,
    enable_logger,
    parameter = "u64",
    error = "ContractError"
)]
fn close(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut Logger,
) -> Result<(), ContractError> {
    delegation::close(ctx, host, logger)
}

#[receive(
    contract = "mandate",
    name = "getMandate",
    parameter = "u64",
    return_value = "Mandate",
    error = "ContractError"
)]
fn get_mandate(ctx: &ReceiveContext, host: &Host<State>) -> Result<Mandate, ContractError> {
    let id: u64 = ctx.parameter_cursor().get()?;
    mandate::load(host.state(), id)
}

#[receive(
    contract = "mandate",
    name = "isAgent",
    parameter = "AccountAddress",
    return_value = "bool",
    error = "ContractError"
)]
fn is_agent(ctx: &ReceiveContext, host: &Host<State>) -> Result<bool, ContractError> {
    let agent: AccountAddress = ctx.parameter_cursor().get()?;
    let canonical = mandate::canonical_account(agent);
    Ok(host.state().agents.contains(&canonical))
}

#[receive(
    contract = "mandate",
    name = "isReceiptUsed",
    parameter = "[u8; 32]",
    return_value = "bool",
    error = "ContractError"
)]
fn is_receipt_used(ctx: &ReceiveContext, host: &Host<State>) -> Result<bool, ContractError> {
    let receipt: [u8; 32] = ctx.parameter_cursor().get()?;
    Ok(host.state().receipts.contains(&receipt))
}

#[receive(
    contract = "mandate",
    name = "getTotals",
    return_value = "Totals",
    error = "ContractError"
)]
fn get_totals(_ctx: &ReceiveContext, host: &Host<State>) -> Result<Totals, ContractError> {
    let state = host.state();
    Ok(Totals {
        owner: state.owner,
        default_evaluator: state.default_evaluator,
        network_id: state.network_id,
        mandate_count: state.next_id.saturating_sub(1),
        total_funded: state.total_funded,
        total_settled: state.total_settled,
        total_refunded: state.total_refunded,
        balance: host.self_balance().micro_ccd(),
    })
}
