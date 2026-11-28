//! On-chain mandate registry.
//!
//! A root mandate is funded by the CCD sent with `createRoot`. That amount is
//! the budget. Delegating inserts a child and increases the parent's
//! `allocated` field; it does not accept CCD and does not increase the
//! contract balance. Settlement transfers CCD to the holder and increases
//! `spent`. For every mandate, `spent + allocated <= budget`.
//!
//! Agent accounts are an allowlist maintained by the instance owner. This is
//! not a CIS-8004 registry check. The evaluator is the account configured at
//! init; that account must be the sender of `settle`.
#![no_std]

use concordium_std::*;

mod delegation;
mod errors;
mod mandate;
mod settlement;

pub use delegation::{CreateRootParams, DelegateParams};
pub use errors::ContractError;
pub use mandate::{InitParams, Mandate, MAX_DEPTH, SCOPE_ANALYZE, SCOPE_READ};
pub use settlement::SettleParams;

use mandate::State;

#[init(
    contract = "mandate",
    parameter = "InitParams",
    error = "ContractError"
)]
fn init(ctx: &InitContext, state_builder: &mut StateBuilder) -> Result<State, ContractError> {
    let params: InitParams = ctx.parameter_cursor().get()?;
    Ok(State {
        owner: ctx.init_origin(),
        evaluator: params.evaluator,
        next_id: 1,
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
