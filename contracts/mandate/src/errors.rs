use concordium_std::*;

/// Reject reasons for the mandate contract.
///
/// A rejected call leaves state and balances unchanged. The chain rolls the
/// transaction back, including any transfer that fails after a local write.
#[derive(Debug, PartialEq, Eq, Reject, Serial, Deserial, SchemaType)]
pub enum ContractError {
    #[from(ParseError)]
    Parse,
    /// Sender was a contract. Mandate actions require an account.
    ContractSender,
    /// Root creation and agent registration are limited to the instance owner.
    OwnerRequired,
    /// Sender is neither the mandate holder, its issuer, nor the owner.
    Unauthorized,
    /// Holder account is not on the owner-maintained agent list.
    UnknownAgent,
    /// That account is already registered.
    AlreadyRegistered,
    /// No mandate with this id.
    UnknownMandate,
    /// The mandate, or one of its ancestors, is revoked, closed, or expired.
    Inactive,
    /// This mandate was created with delegation disabled.
    DelegationDisabled,
    /// Child scope or settlement operation is not a subset of the mandate scope.
    ScopeEscalation,
    /// Child expiry is later than the parent expiry.
    ExpirationEscalation,
    /// Expiry is not strictly later than the current block time.
    InvalidExpiration,
    /// Scope bitmask is empty.
    InvalidScope,
    /// Amount is zero. Balances are positive integer microCCD.
    InvalidAmount,
    /// The reservation or payment would make spent + allocated exceed budget.
    BudgetExceeded,
    /// The parent chain is longer than [`crate::MAX_DEPTH`].
    DepthExceeded,
    /// Checked arithmetic failed.
    Overflow,
    /// Settlement must be submitted by the configured evaluator account.
    EvaluatorRequired,
    /// This receipt was already used.
    DuplicateReceipt,
    /// Receipt or evidence hash is 32 zero bytes.
    InvalidReceipt,
    /// Mandate is already revoked or closed.
    AlreadyRevoked,
    /// Close is only valid once the mandate or an ancestor is revoked or expired.
    NotClosable,
    /// Child reservations are still outstanding. Close those mandates first.
    ChildrenOutstanding,
    /// CCD transfer to the holder or owner account failed.
    TransferFailed,
    /// The contract log was rejected.
    LogFailed,
}
