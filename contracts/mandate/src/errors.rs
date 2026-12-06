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
    /// Sender is not authorized for this action on this mandate.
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
    /// Reservation is below MIN_MANDATE_BUDGET (anti-dust protection).
    BelowMinimumBudget,
    /// Parent already has MAX_CHILDREN_PER_MANDATE open children.
    ChildrenLimitExceeded,
    /// Claim grace window exceeds MAX_CLAIM_GRACE_MS or parent's claim_grace_ms.
    InvalidClaimGrace,
    /// The reservation or payment would make settled + refunded + allocated exceed budget.
    BudgetExceeded,
    /// The parent chain is longer than [`crate::MAX_DEPTH`].
    DepthExceeded,
    /// Checked arithmetic failed.
    Overflow,
    /// Direct settlement must be submitted by the mandate's configured evaluator account.
    EvaluatorRequired,
    /// Settlement voucher targets a different contract instance.
    InvalidVoucher,
    /// Settlement voucher claim deadline has passed.
    VoucherExpired,
    /// Evaluator account signature verification failed.
    InvalidSignature,
    /// This receipt was already used.
    DuplicateReceipt,
    /// Receipt or evidence hash is 32 zero bytes.
    InvalidReceipt,
    /// Mandate is already revoked or closed.
    AlreadyRevoked,
    /// Close is only valid once the settlement window (including claim grace) has ended.
    NotClosable,
    /// Child reservations are still outstanding. Close those mandates first.
    ChildrenOutstanding,
    /// CCD transfer to the holder or owner account failed.
    TransferFailed,
    /// The contract log was rejected.
    LogFailed,
}

#[cfg(test)]
mod reject_codes {
    use super::ContractError;
    use concordium_std::Reject;

    fn code(err: ContractError) -> i32 {
        Reject::from(err).error_code.get()
    }

    #[test]
    fn v2_reject_codes_match_the_live_deployment() {
        // Concordium assigns -1, -2, ... in enum declaration order.
        // These are the codes observed on testnet contract <13269, 0>.
        assert_eq!(code(ContractError::Unauthorized), -4);
        assert_eq!(code(ContractError::BudgetExceeded), -18);
        assert_eq!(code(ContractError::DuplicateReceipt), -25);
        assert_eq!(code(ContractError::NotClosable), -28);
    }
}
