//! Integration, adversarial, cryptographic voucher, and NRG tests against the
//! compiled v2 Wasm module.
//! Run with: cargo concordium test --out mandate.wasm.v1
use concordium_smart_contract_testing::*;
use ed25519_dalek::Signer as _;
use concordium_std::{
    from_bytes, AccountSignatures, CredentialSignatures, Serial, Signature, SignatureEd25519,
};
use mandate::*;
use std::collections::BTreeMap;

const NOW: u64 = 1_000;
const EXPIRY: u64 = 50_000;
const WASM: &str = "mandate.wasm.v1";

fn addr(tag: u8) -> AccountAddress {
    let mut bytes = [0u8; 32];
    bytes[0] = tag;
    AccountAddress(bytes)
}

const OWNER: u8 = 0;
const PRIMARY: u8 = 1;
const DATA: u8 = 2;
const ANALYSIS: u8 = 3;
const EVALUATOR: u8 = 4;
const ALT_EVALUATOR: u8 = 5;

fn signing_key(seed: u8) -> ed25519::SigningKey {
    ed25519::SigningKey::from_bytes(&[seed; 32])
}

fn account_with_key(tag: u8, seed: u8, balance: Amount) -> Account {
    let sk = signing_key(seed);
    let vk = sk.verifying_key();
    let mut cred_keys = BTreeMap::new();
    cred_keys.insert(0u8.into(), VerifyKey::Ed25519VerifyKey(vk));
    let mut creds = BTreeMap::new();
    creds.insert(
        0u8.into(),
        CredentialPublicKeys {
            keys: cred_keys,
            threshold: SignatureThreshold::try_from(1u8).expect("threshold"),
        },
    );
    Account::new_with_keys(
        addr(tag),
        AccountBalance::new(balance, Amount::zero(), Amount::zero()).expect("balance"),
        AccountAccessStructure {
            threshold: AccountThreshold::try_from(1u8).expect("threshold"),
            keys: creds,
        },
    )
}

fn sign_voucher(voucher: &SettlementVoucher, seed: u8) -> AccountSignatures {
    let sk = signing_key(seed);
    let raw = sk.try_sign(&voucher.signing_bytes()).expect("sign").to_bytes();
    let mut key_sigs = BTreeMap::new();
    key_sigs.insert(0u8, Signature::Ed25519(SignatureEd25519(raw)));
    let mut cred_sigs = BTreeMap::new();
    cred_sigs.insert(0u8, CredentialSignatures { sigs: key_sigs });
    AccountSignatures { sigs: cred_sigs }
}

struct World {
    chain: Chain,
    contract: ContractAddress,
}

fn world_at(millis: u64) -> World {
    let mut chain = Chain::builder()
        .block_time(Timestamp::from_timestamp_millis(millis))
        .build()
        .expect("chain");
    for tag in 0..4 {
        chain.create_account(Account::new(addr(tag), Amount::from_ccd(10_000)));
    }
    chain.create_account(account_with_key(EVALUATOR, 44, Amount::from_ccd(10_000)));
    chain.create_account(account_with_key(ALT_EVALUATOR, 55, Amount::from_ccd(10_000)));

    let module = module_load_v1(WASM).expect("wasm module");
    let deployment = chain
        .module_deploy_v1(Signer::with_one_key(), addr(OWNER), module)
        .expect("deploy");
    let init = chain
        .contract_init(
            Signer::with_one_key(),
            addr(OWNER),
            Energy::from(100_000),
            InitContractPayload {
                mod_ref: deployment.module_reference,
                init_name: OwnedContractName::new_unchecked("init_mandate".into()),
                param: OwnedParameter::from_serial(&InitParams {
                    evaluator: addr(EVALUATOR),
                    network_id: 2,
                })
                .expect("init param"),
                amount: Amount::zero(),
            },
        )
        .expect("init");
    let contract = init.contract_address;
    let mut world = World { chain, contract };
    for tag in [PRIMARY, DATA, ANALYSIS] {
        world
            .update(OWNER, "registerAgent", &addr(tag), Amount::zero())
            .expect("register agent");
    }
    world
}

fn world() -> World {
    world_at(NOW)
}

impl World {
    fn update<T: Serial>(
        &mut self,
        sender: u8,
        entrypoint: &str,
        param: &T,
        amount: Amount,
    ) -> Result<ContractInvokeSuccess, ContractInvokeError> {
        self.chain.contract_update(
            Signer::with_one_key(),
            addr(sender),
            Address::Account(addr(sender)),
            Energy::from(100_000),
            UpdateContractPayload {
                amount,
                address: self.contract,
                receive_name: OwnedReceiveName::new_unchecked(format!("mandate.{entrypoint}")),
                message: OwnedParameter::from_serial(param).expect("parameter"),
            },
        )
    }

    fn id_of(&mut self, sender: u8, entrypoint: &str, param: &impl Serial, amount: Amount) -> u64 {
        self.update(sender, entrypoint, param, amount)
            .unwrap_or_else(|err| panic!("{entrypoint} failed: {err:?}"))
            .parse_return_value()
            .expect("mandate id")
    }

    fn reject<T: Serial>(
        &mut self,
        sender: u8,
        entrypoint: &str,
        param: &T,
        amount: Amount,
    ) -> ContractError {
        let err = self
            .update(sender, entrypoint, param, amount)
            .expect_err("call should reject");
        err.parse_return_value().expect("contract error")
    }

    fn view<P: Serial, R: concordium_std::Deserial>(&self, entrypoint: &str, param: &P) -> R {
        let invoke = self
            .chain
            .contract_invoke(
                addr(OWNER),
                Address::Account(addr(OWNER)),
                Energy::from(100_000),
                UpdateContractPayload {
                    amount: Amount::zero(),
                    address: self.contract,
                    receive_name: OwnedReceiveName::new_unchecked(format!("mandate.{entrypoint}")),
                    message: OwnedParameter::from_serial(param).expect("param"),
                },
            )
            .unwrap_or_else(|err| panic!("{entrypoint} view failed: {err:?}"));
        invoke.parse_return_value().expect("return value")
    }

    fn mandate(&self, id: u64) -> Mandate {
        self.view("getMandate", &id)
    }

    fn totals(&self) -> Totals {
        self.view("getTotals", &())
    }

    fn is_agent(&self, account: AccountAddress) -> bool {
        self.view("isAgent", &account)
    }

    fn is_receipt_used(&self, receipt: [u8; 32]) -> bool {
        self.view("isReceiptUsed", &receipt)
    }

    fn balance(&self) -> Amount {
        self.chain.contract_balance(self.contract).expect("balance")
    }
}

fn root_params(scope: u32, delegable: bool) -> CreateRootParams {
    CreateRootParams {
        holder: addr(PRIMARY),
        scope,
        expires: Timestamp::from_timestamp_millis(EXPIRY),
        delegable,
        evaluator: None,
        claim_grace_ms: 0,
    }
}

fn child_params(
    parent: u64,
    holder: u8,
    scope: u32,
    budget: u64,
    expires: u64,
    delegable: bool,
) -> DelegateParams {
    DelegateParams {
        parent,
        holder: addr(holder),
        scope,
        budget,
        expires: Timestamp::from_timestamp_millis(expires),
        delegable,
        evaluator: None,
        claim_grace_ms: 0,
    }
}

fn micro(ccd: u64) -> u64 {
    ccd * 1_000_000
}

fn settle(id: u64, cost: u64, tag: u8) -> SettleParams {
    let mut receipt = [0u8; 32];
    receipt[0] = tag;
    let mut evidence = [0u8; 32];
    evidence[0] = tag;
    evidence[1] = 1;
    SettleParams {
        id,
        operation: SCOPE_READ,
        cost,
        receipt,
        evidence,
    }
}

fn decoded_events(update: &ContractInvokeSuccess) -> Vec<Event> {
    update
        .events()
        .flat_map(|(_, events)| events.iter())
        .map(|raw| from_bytes::<Event>(raw.as_ref()).expect("valid Event schema bytes"))
        .collect()
}

#[test]
fn funded_root_reserves_child_and_rejects_overspend() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ | SCOPE_ANALYZE, true),
        Amount::from_ccd(100),
    );
    let data = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, micro(25), EXPIRY, false),
        Amount::zero(),
    );
    let _analysis = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, ANALYSIS, SCOPE_ANALYZE, micro(35), EXPIRY, false),
        Amount::zero(),
    );
    let validation = child_params(root, DATA, SCOPE_READ, micro(15), EXPIRY, false);
    w.update(PRIMARY, "delegate", &validation, Amount::zero())
        .expect("15 CCD still fits");

    let too_much = child_params(root, DATA, SCOPE_READ, micro(50), EXPIRY, false);
    assert_eq!(
        w.reject(PRIMARY, "delegate", &too_much, Amount::zero()),
        ContractError::BudgetExceeded
    );

    let parent = w.mandate(root);
    assert_eq!(parent.allocated, micro(75));
    assert_eq!(parent.active_children, 3);
    assert_eq!(parent.settled, 0);
    assert_eq!(parent.refunded, 0);
    assert_eq!(parent.available().unwrap(), micro(25));
    assert_eq!(w.mandate(data).budget, micro(25));
    assert_eq!(w.balance(), Amount::from_ccd(100));
}

#[test]
fn nested_budget_is_conserved() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(100),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, micro(60), EXPIRY, true),
        Amount::zero(),
    );
    w.update(
        DATA,
        "delegate",
        &child_params(child, ANALYSIS, SCOPE_READ, micro(40), EXPIRY - 1, false),
        Amount::zero(),
    )
    .expect("nested 40");
    assert_eq!(
        w.reject(
            DATA,
            "delegate",
            &child_params(child, ANALYSIS, SCOPE_READ, micro(21), EXPIRY - 1, false),
            Amount::zero(),
        ),
        ContractError::BudgetExceeded
    );
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(root, ANALYSIS, SCOPE_READ, micro(41), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::BudgetExceeded
    );
    assert_eq!(w.mandate(child).allocated, micro(40));
    assert_eq!(w.mandate(root).allocated, micro(60));
    assert_eq!(w.balance(), Amount::from_ccd(100));
}

#[test]
fn rejected_delegation_leaves_parent_unchanged() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(100),
    );
    let before = w.mandate(root);
    let balance = w.balance();
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(root, 9, SCOPE_READ, micro(1), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::UnknownAgent
    );
    assert_eq!(w.mandate(root), before);
    assert_eq!(w.balance(), balance);
}

#[test]
fn scope_expiry_actor_and_registration_are_enforced() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(root, DATA, SCOPE_ANALYZE, micro(1), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::ScopeEscalation
    );
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(root, DATA, SCOPE_READ, micro(1), EXPIRY + 1, false),
            Amount::zero(),
        ),
        ContractError::ExpirationEscalation
    );
    assert_eq!(
        w.reject(
            ANALYSIS,
            "delegate",
            &child_params(root, DATA, SCOPE_READ, micro(1), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::Unauthorized
    );
    assert_eq!(
        w.reject(DATA, "registerAgent", &addr(DATA), Amount::zero()),
        ContractError::OwnerRequired
    );
    assert_eq!(w.mandate(root).allocated, 0);
}

#[test]
fn delegation_can_be_disabled() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, micro(2), EXPIRY, false),
        Amount::zero(),
    );
    assert_eq!(
        w.reject(
            DATA,
            "delegate",
            &child_params(child, ANALYSIS, SCOPE_READ, micro(1), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::DelegationDisabled
    );
}

#[test]
fn revoked_ancestor_blocks_descendants_when_grace_is_zero() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, micro(4), EXPIRY, true),
        Amount::zero(),
    );
    w.update(OWNER, "revoke", &root, Amount::zero())
        .expect("revoke root");
    assert_eq!(
        w.reject(
            DATA,
            "delegate",
            &child_params(child, ANALYSIS, SCOPE_READ, micro(1), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::Inactive
    );
    assert_eq!(
        w.reject(
            EVALUATOR,
            "settle",
            &settle(child, micro(1), 1),
            Amount::zero()
        ),
        ContractError::Inactive
    );
}

#[test]
fn two_phase_revocation_blocks_delegation_but_honors_claim_grace_window() {
    let mut w = world();
    let grace = 10_000u64;
    let root = w.id_of(
        OWNER,
        "createRoot",
        &CreateRootParams {
            holder: addr(PRIMARY),
            scope: SCOPE_READ,
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: true,
            evaluator: None,
            claim_grace_ms: grace,
        },
        Amount::from_ccd(100),
    );
    // Child cannot escalate claim_grace_ms above its parent.
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &DelegateParams {
                parent: root,
                holder: addr(DATA),
                scope: SCOPE_READ,
                budget: micro(40),
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: true,
                evaluator: None,
                claim_grace_ms: grace + 1,
            },
            Amount::zero(),
        ),
        ContractError::InvalidClaimGrace
    );

    let child = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: addr(DATA),
            scope: SCOPE_READ,
            budget: micro(40),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: true,
            evaluator: None,
            claim_grace_ms: grace,
        },
        Amount::zero(),
    );

    // Owner revokes root at t = 1_000. Grace lasts until t = 11_000.
    w.update(OWNER, "revoke", &root, Amount::zero())
        .expect("revoke root");

    // New delegation stops IMMEDIATELY.
    assert_eq!(
        w.reject(
            DATA,
            "delegate",
            &child_params(child, ANALYSIS, SCOPE_READ, micro(5), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::Inactive
    );

    // Close is blocked while the grace window is still open.
    assert_eq!(
        w.reject(OWNER, "close", &child, Amount::zero()),
        ContractError::NotClosable
    );

    // Earned work settles cleanly during the grace window (front-run defense).
    w.chain
        .tick_block_time(Duration::from_millis(5_000))
        .expect("inside grace");
    w.update(
        EVALUATOR,
        "settle",
        &settle(child, micro(25), 11),
        Amount::zero(),
    )
    .expect("settle inside grace window");

    // Once grace expires (t = 11_000), settlement closes and refund unlocks.
    w.chain
        .tick_block_time(Duration::from_millis(5_000))
        .expect("end of grace");
    assert_eq!(
        w.reject(
            EVALUATOR,
            "settle",
            &settle(child, micro(5), 12),
            Amount::zero(),
        ),
        ContractError::Inactive
    );
    w.update(OWNER, "close", &child, Amount::zero())
        .expect("close child after grace");
    w.update(OWNER, "close", &root, Amount::zero())
        .expect("close root after grace");

    let closed_root = w.mandate(root);
    assert_eq!(closed_root.settled, micro(25));
    assert_eq!(closed_root.refunded, micro(75));
    assert_eq!(w.balance(), Amount::zero());
}

#[test]
fn expired_mandate_rejects_new_work() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    w.chain
        .tick_block_time(Duration::from_millis(EXPIRY))
        .expect("advance time");
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(root, DATA, SCOPE_READ, micro(1), EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::Inactive
    );
}

#[test]
fn settlement_pays_holder_once_and_conserves_totals() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(100),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, micro(25), EXPIRY, false),
        Amount::zero(),
    );
    let payment = settle(child, micro(25), 7);
    let update = w
        .update(EVALUATOR, "settle", &payment, Amount::zero())
        .expect("settle");
    assert_eq!(
        update.account_transfers().collect::<Vec<_>>(),
        vec![(w.contract, Amount::from_ccd(25), addr(DATA))]
    );
    assert_eq!(
        w.reject(EVALUATOR, "settle", &payment, Amount::zero()),
        ContractError::DuplicateReceipt
    );
    assert_eq!(w.mandate(child).settled, micro(25));
    assert_eq!(w.mandate(child).available().unwrap(), 0);
    assert_eq!(w.mandate(root).settled, 0);
    assert_eq!(w.mandate(root).allocated, micro(25));
    assert_eq!(w.balance(), Amount::from_ccd(75));

    let totals = w.totals();
    assert_eq!(totals.total_funded, micro(100));
    assert_eq!(totals.total_settled, micro(25));
    assert_eq!(totals.total_refunded, 0);
    assert_eq!(totals.balance, micro(75));
}

#[test]
fn holder_cannot_direct_settle_and_failed_transfer_rolls_back() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, micro(4), EXPIRY, false),
        Amount::zero(),
    );
    assert_eq!(
        w.reject(DATA, "settle", &settle(child, micro(1), 3), Amount::zero()),
        ContractError::EvaluatorRequired
    );

    let missing = addr(9);
    w.update(OWNER, "registerAgent", &missing, Amount::zero())
        .expect("register missing account");
    let ghost = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: missing,
            scope: SCOPE_READ,
            budget: micro(1),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: None,
            claim_grace_ms: 0,
        },
        Amount::zero(),
    );
    assert_eq!(
        w.reject(
            EVALUATOR,
            "settle",
            &settle(ghost, micro(1), 4),
            Amount::zero()
        ),
        ContractError::TransferFailed
    );
    assert_eq!(w.mandate(ghost).settled, 0);
    assert!(!w.is_receipt_used(settle(ghost, micro(1), 4).receipt));
    assert_eq!(w.totals().total_settled, 0);
    assert_eq!(w.balance(), Amount::from_ccd(10));
}

#[test]
fn cryptographic_voucher_settlement_and_replay_defenses() {
    let mut w = world();
    // Owner appoints dedicated root evaluator (ALT_EVALUATOR); descendants inherit it.
    let root = w.id_of(
        OWNER,
        "createRoot",
        &CreateRootParams {
            holder: addr(PRIMARY),
            scope: SCOPE_READ | SCOPE_ANALYZE,
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: true,
            evaluator: Some(addr(ALT_EVALUATOR)),
            claim_grace_ms: 0,
        },
        Amount::from_ccd(100),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: addr(DATA),
            scope: SCOPE_READ,
            budget: micro(60),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: Some(addr(ALT_EVALUATOR)),
            claim_grace_ms: 0,
        },
        Amount::zero(),
    );

    let voucher = SettlementVoucher {
        network_id: 2,
        contract: w.contract,
        mandate_id: child,
        operation: SCOPE_READ,
        cost: micro(25),
        receipt: [77u8; 32],
        evidence: [88u8; 32],
        claim_deadline: Timestamp::from_timestamp_millis(EXPIRY),
    };

    // 1. Default evaluator (seed 44) cannot sign for a mandate bound to ALT_EVALUATOR (seed 55).
    let wrong_eval_sig = sign_voucher(&voucher, 44);
    assert_eq!(
        w.reject(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher,
                signatures: wrong_eval_sig,
            },
            Amount::zero(),
        ),
        ContractError::InvalidSignature
    );

    // 2. Cross-contract replay is rejected.
    let wrong_contract = SettlementVoucher {
        contract: ContractAddress::new(w.contract.index + 1, 0),
        ..voucher
    };
    let wrong_contract_sig = sign_voucher(&wrong_contract, 55);
    assert_eq!(
        w.reject(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher: wrong_contract,
                signatures: wrong_contract_sig,
            },
            Amount::zero(),
        ),
        ContractError::InvalidVoucher
    );

    // 3. Expired voucher is rejected.
    let expired_voucher = SettlementVoucher {
        claim_deadline: Timestamp::from_timestamp_millis(NOW - 1),
        ..voucher
    };
    let expired_sig = sign_voucher(&expired_voucher, 55);
    assert_eq!(
        w.reject(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher: expired_voucher,
                signatures: expired_sig,
            },
            Amount::zero(),
        ),
        ContractError::VoucherExpired
    );

    // 4. Tampering with cost after signing fails signature check.
    let valid_sig = sign_voucher(&voucher, 55);
    let tampered = SettlementVoucher {
        cost: micro(26),
        ..voucher
    };
    assert_eq!(
        w.reject(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher: tampered,
                signatures: sign_voucher(&voucher, 55),
            },
            Amount::zero(),
        ),
        ContractError::InvalidSignature
    );

    // 5. Unrelated third party cannot submit the holder's voucher.
    assert_eq!(
        w.reject(
            ANALYSIS,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher,
                signatures: sign_voucher(&voucher, 55),
            },
            Amount::zero(),
        ),
        ContractError::Unauthorized
    );

    // 6. Holder claims CCD directly, paying their own gas.
    let update = w
        .update(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher,
                signatures: valid_sig,
            },
            Amount::zero(),
        )
        .expect("holder voucher claim");
    assert_eq!(
        update.account_transfers().collect::<Vec<_>>(),
        vec![(w.contract, Amount::from_ccd(25), addr(DATA))]
    );
    let events = decoded_events(&update);
    assert_eq!(
        events,
        vec![Event::Settled {
            id: child,
            operation: SCOPE_READ,
            cost: micro(25),
            receipt: [77u8; 32],
            evidence: [88u8; 32],
            evaluator: addr(ALT_EVALUATOR),
            via_voucher: true,
        }]
    );

    // 7. Replaying the same signed voucher is rejected.
    assert_eq!(
        w.reject(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher,
                signatures: sign_voucher(&voucher, 55),
            },
            Amount::zero(),
        ),
        ContractError::DuplicateReceipt
    );
}

#[test]
fn close_separates_settled_from_refunded_and_reclaims_exact_remainder() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(100),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, micro(60), EXPIRY, false),
        Amount::zero(),
    );
    w.update(
        EVALUATOR,
        "settle",
        &settle(child, micro(20), 1),
        Amount::zero(),
    )
    .expect("partial settle");
    assert_eq!(
        w.reject(OWNER, "close", &child, Amount::zero()),
        ContractError::NotClosable
    );

    w.update(OWNER, "revoke", &root, Amount::zero())
        .expect("revoke");
    w.update(OWNER, "close", &child, Amount::zero())
        .expect("close child");
    let parent = w.mandate(root);
    assert_eq!(parent.settled, micro(20));
    assert_eq!(parent.refunded, 0);
    assert_eq!(parent.allocated, 0);
    assert_eq!(parent.active_children, 0);
    assert_eq!(parent.available().unwrap(), micro(80));
    assert!(w.mandate(child).closed);

    let owner_before = w.chain.account_balance_available(addr(OWNER)).unwrap();
    let closed = w
        .update(OWNER, "close", &root, Amount::zero())
        .expect("close root");
    assert_eq!(
        closed.account_transfers().collect::<Vec<_>>(),
        vec![(w.contract, Amount::from_ccd(80), addr(OWNER))]
    );
    let final_root = w.mandate(root);
    assert_eq!(final_root.settled, micro(20));
    assert_eq!(final_root.refunded, micro(80));
    assert_eq!(final_root.available().unwrap(), 0);
    assert_eq!(w.balance(), Amount::zero());

    let totals = w.totals();
    assert_eq!(totals.total_funded, micro(100));
    assert_eq!(totals.total_settled, micro(20));
    assert_eq!(totals.total_refunded, micro(80));
    assert_eq!(totals.balance, 0);

    let owner_after = w.chain.account_balance_available(addr(OWNER)).unwrap();
    assert!(owner_after > owner_before);
}

#[test]
fn dust_and_fanout_griefing_are_blocked() {
    let mut w = world();
    // Root below minimum budget is rejected.
    assert_eq!(
        w.reject(
            OWNER,
            "createRoot",
            &root_params(SCOPE_READ, true),
            Amount::from_micro_ccd(MIN_MANDATE_BUDGET - 1),
        ),
        ContractError::BelowMinimumBudget
    );

    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    // 1-microCCD dust child is rejected.
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(root, DATA, SCOPE_READ, 1, EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::BelowMinimumBudget
    );

    // Exactly MAX_CHILDREN_PER_MANDATE children succeed; the next is rejected.
    let mut children = Vec::new();
    for _ in 0..MAX_CHILDREN_PER_MANDATE {
        let id = w.id_of(
            PRIMARY,
            "delegate",
            &child_params(root, DATA, SCOPE_READ, MIN_MANDATE_BUDGET, EXPIRY, false),
            Amount::zero(),
        );
        children.push(id);
    }
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(root, DATA, SCOPE_READ, MIN_MANDATE_BUDGET, EXPIRY, false),
            Amount::zero(),
        ),
        ContractError::ChildrenLimitExceeded
    );

    // Closing one child frees its slot and allows a new delegation.
    w.update(PRIMARY, "revoke", &children[0], Amount::zero())
        .expect("revoke one child");
    w.update(PRIMARY, "close", &children[0], Amount::zero())
        .expect("close one child");
    assert_eq!(w.mandate(root).active_children, MAX_CHILDREN_PER_MANDATE - 1);
    w.id_of(
        PRIMARY,
        "delegate",
        &child_params(root, DATA, SCOPE_READ, MIN_MANDATE_BUDGET, EXPIRY, false),
        Amount::zero(),
    );
}

#[test]
fn depth_is_bounded_and_worst_case_nrg_is_small() {
    let mut w = world();
    let mut chain_ids = Vec::new();
    let mut parent = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    chain_ids.push(parent);
    for _ in 0..(MAX_DEPTH - 1) {
        let update = w
            .update(
                PRIMARY,
                "delegate",
                &child_params(parent, PRIMARY, SCOPE_READ, micro(1), EXPIRY, true),
                Amount::zero(),
            )
            .expect("depth delegation");
        assert!(
            update.energy_used < Energy::from(5_000),
            "delegate at depth {} used {} NRG",
            chain_ids.len() + 1,
            update.energy_used
        );
        parent = update.parse_return_value().expect("id");
        chain_ids.push(parent);
    }
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &child_params(parent, PRIMARY, SCOPE_READ, MIN_MANDATE_BUDGET, EXPIRY, true),
            Amount::zero(),
        ),
        ContractError::DepthExceeded
    );

    // Settle at max depth (8), revoke root, and close bottom-up, asserting NRG bounds.
    let settle_update = w
        .update(
            EVALUATOR,
            "settle",
            &settle(parent, MIN_MANDATE_BUDGET, 99),
            Amount::zero(),
        )
        .expect("settle at depth 8");
    assert!(settle_update.energy_used < Energy::from(5_000));

    w.update(OWNER, "revoke", &chain_ids[0], Amount::zero())
        .expect("revoke root");
    for &id in chain_ids.iter().rev() {
        let close_update = w
            .update(OWNER, "close", &id, Amount::zero())
            .expect("close bottom up");
        assert!(
            close_update.energy_used < Energy::from(5_000),
            "close id {id} used {} NRG",
            close_update.energy_used
        );
    }
    assert_eq!(w.balance(), Amount::zero());
    assert!(w.is_agent(addr(PRIMARY)));
    assert!(!w.is_agent(addr(99)));
    assert!(w.is_receipt_used(settle(parent, MIN_MANDATE_BUDGET, 99).receipt));
}

#[test]
fn event_stream_alone_reconstructs_full_dag_and_reconciles_with_chain() {
    let mut w = world();
    let mut stream: Vec<Event> = Vec::new();

    // Capture events across a multi-level lifecycle with direct + voucher settlement and full refund.
    let u1 = w
        .update(
            OWNER,
            "createRoot",
            &CreateRootParams {
                holder: addr(PRIMARY),
                scope: SCOPE_READ | SCOPE_ANALYZE,
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: true,
                evaluator: Some(addr(ALT_EVALUATOR)),
                claim_grace_ms: 5_000,
            },
            Amount::from_ccd(100),
        )
        .expect("root");
    let root: u64 = u1.parse_return_value().unwrap();
    stream.extend(decoded_events(&u1));

    let u2 = w
        .update(
            PRIMARY,
            "delegate",
            &DelegateParams {
                parent: root,
                holder: addr(DATA),
                scope: SCOPE_READ,
                budget: micro(60),
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: true,
                evaluator: None,
                claim_grace_ms: 5_000,
            },
            Amount::zero(),
        )
        .expect("child");
    let child: u64 = u2.parse_return_value().unwrap();
    stream.extend(decoded_events(&u2));

    let u3 = w
        .update(
            DATA,
            "delegate",
            &DelegateParams {
                parent: child,
                holder: addr(ANALYSIS),
                scope: SCOPE_READ,
                budget: micro(25),
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: false,
                evaluator: None,
                claim_grace_ms: 2_000,
            },
            Amount::zero(),
        )
        .expect("grandchild");
    let grandchild: u64 = u3.parse_return_value().unwrap();
    stream.extend(decoded_events(&u3));

    // Grandchild claims via voucher signed by inherited ALT_EVALUATOR.
    let voucher = SettlementVoucher {
        network_id: 2,
        contract: w.contract,
        mandate_id: grandchild,
        operation: SCOPE_READ,
        cost: micro(15),
        receipt: [31u8; 32],
        evidence: [32u8; 32],
        claim_deadline: Timestamp::from_timestamp_millis(EXPIRY),
    };
    let u4 = w
        .update(
            ANALYSIS,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher,
                signatures: sign_voucher(&voucher, 55),
            },
            Amount::zero(),
        )
        .expect("voucher settle");
    stream.extend(decoded_events(&u4));

    let u5 = w.update(OWNER, "revoke", &root, Amount::zero()).expect("revoke");
    stream.extend(decoded_events(&u5));

    w.chain
        .tick_block_time(Duration::from_millis(5_000))
        .expect("grace elapsed");
    for id in [grandchild, child, root] {
        let u = w.update(OWNER, "close", &id, Amount::zero()).expect("close");
        stream.extend(decoded_events(&u));
    }

    // Pure event-sourced fold (zero getMandate queries during replay).
    let mut replayed: BTreeMap<u64, Mandate> = BTreeMap::new();
    let mut funded = 0u64;
    let mut settled = 0u64;
    let mut refunded = 0u64;

    for ev in stream {
        match ev {
            Event::AgentRegistered { .. } => {}
            Event::Created {
                id,
                parent,
                issuer,
                holder,
                evaluator,
                scope,
                budget,
                expires,
                claim_grace_ms,
                delegable,
            } => {
                if let Some(pid) = parent {
                    let p = replayed.get_mut(&pid).unwrap();
                    p.allocated += budget;
                    p.active_children += 1;
                    let mut cur = pid;
                    while let Some(up) = replayed[&cur].parent {
                        cur = up;
                    }
                    replayed.get_mut(&cur).unwrap().open_descendants += 1;
                } else {
                    funded += budget;
                }
                replayed.insert(
                    id,
                    Mandate {
                        parent,
                        issuer,
                        holder,
                        evaluator,
                        scope,
                        budget,
                        settled: 0,
                        refunded: 0,
                        allocated: 0,
                        active_children: 0,
                        open_descendants: 0,
                        expires,
                        claim_grace_ms,
                        revoked_at: None,
                        delegable,
                        closed: false,
                    },
                );
            }
            Event::Settled { id, cost, .. } => {
                replayed.get_mut(&id).unwrap().settled += cost;
                settled += cost;
            }
            Event::Revoked { id, revoked_at, .. } => {
                replayed.get_mut(&id).unwrap().revoked_at = Some(revoked_at);
            }
            Event::Closed {
                id,
                released,
                refunded_to_owner,
            } => {
                let node = replayed[&id];
                if let Some(pid) = node.parent {
                    assert!(!refunded_to_owner);
                    let p = replayed.get_mut(&pid).unwrap();
                    p.allocated -= node.budget;
                    p.active_children -= 1;
                    p.settled += node.settled;
                    let mut cur = pid;
                    while let Some(up) = replayed[&cur].parent {
                        cur = up;
                    }
                    replayed.get_mut(&cur).unwrap().open_descendants -= 1;
                } else {
                    assert!(refunded_to_owner);
                    replayed.get_mut(&id).unwrap().refunded += released;
                    refunded += released;
                }
                replayed.get_mut(&id).unwrap().closed = true;
            }
        }
    }

    // Reconcile 100% of replayed state against live Wasm views.
    for (&id, expected) in &replayed {
        assert_eq!(w.mandate(id), *expected, "event replay mismatch on mandate {id}");
    }
    let totals = w.totals();
    assert_eq!(funded, totals.total_funded);
    assert_eq!(settled, totals.total_settled);
    assert_eq!(refunded, totals.total_refunded);
    assert_eq!(funded - settled - refunded, totals.balance);
    assert_eq!(totals.balance, 0);
}

#[test]
fn settlement_voucher_golden_wire_bytes_match_python_encoder() {
    let voucher = SettlementVoucher {
        network_id: 2,
        contract: ContractAddress::new(13175, 0),
        mandate_id: 2,
        operation: 1,
        cost: 25_000_000,
        receipt: [0x11; 32],
        evidence: [0x22; 32],
        claim_deadline: Timestamp::from_timestamp_millis(1_800_000_000_000),
    };
    let bytes = voucher.signing_bytes();
    assert_eq!(bytes.len(), 132);
    let actual_hex: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
    let expected_hex = format!(
        "{}{}{}{}{}{}{}{}{}{}",
        "4d414e4441544547524150483a563200",
        "0200000000000000",
        "7733000000000000",
        "0000000000000000",
        "0200000000000000",
        "01000000",
        "40787d0100000000",
        "11".repeat(32),
        "22".repeat(32),
        "00505c18a3010000",
    );
    assert_eq!(actual_hex, expected_hex);
}

#[test]
fn orchestrator_cannot_substitute_colluding_evaluator_on_delegate() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ | SCOPE_ANALYZE, true),
        Amount::from_ccd(100),
    );
    // Orchestrator (PRIMARY) attempts to swap out the owner's evaluator for ALT_EVALUATOR (colluder).
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &DelegateParams {
                parent: root,
                holder: addr(DATA),
                scope: SCOPE_READ,
                budget: micro(40),
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: false,
                evaluator: Some(addr(ALT_EVALUATOR)),
                claim_grace_ms: 0,
            },
            Amount::zero(),
        ),
        ContractError::Unauthorized
    );
    // Confirming the inherited evaluator (Some(EVALUATOR)) or None succeeds.
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: addr(DATA),
            scope: SCOPE_READ,
            budget: micro(40),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: Some(addr(EVALUATOR)),
            claim_grace_ms: 0,
        },
        Amount::zero(),
    );
    assert_eq!(w.mandate(child).evaluator, addr(EVALUATOR));
}

#[test]
fn voucher_redemption_after_revocation_honors_grace_window_and_blocks_after() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &CreateRootParams {
            holder: addr(PRIMARY),
            scope: SCOPE_READ,
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: true,
            evaluator: Some(addr(EVALUATOR)),
            claim_grace_ms: 10_000,
        },
        Amount::from_ccd(100),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: addr(DATA),
            scope: SCOPE_READ,
            budget: micro(60),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: None,
            claim_grace_ms: 10_000,
        },
        Amount::zero(),
    );

    // Owner revokes root before worker submits its voucher.
    w.update(OWNER, "revoke", &root, Amount::zero())
        .expect("revoke");
    w.chain
        .tick_block_time(Duration::from_millis(5_000))
        .expect("inside grace window");

    // Worker redeems evaluator-signed voucher inside grace window.
    let v1 = SettlementVoucher {
        network_id: 2,
        contract: w.contract,
        mandate_id: child,
        operation: SCOPE_READ,
        cost: micro(25),
        receipt: [91u8; 32],
        evidence: [92u8; 32],
        claim_deadline: Timestamp::from_timestamp_millis(EXPIRY),
    };
    w.update(
        DATA,
        "settleWithVoucher",
        &SettleWithVoucherParams {
            voucher: v1,
            signatures: sign_voucher(&v1, 44),
        },
        Amount::zero(),
    )
    .expect("grace voucher settle");
    assert_eq!(w.mandate(child).settled, micro(25));

    // After grace window expires (10_001ms total), a second voucher is rejected.
    w.chain
        .tick_block_time(Duration::from_millis(5_001))
        .expect("past grace window");
    let v2 = SettlementVoucher {
        network_id: 2,
        contract: w.contract,
        mandate_id: child,
        operation: SCOPE_READ,
        cost: micro(5),
        receipt: [93u8; 32],
        evidence: [94u8; 32],
        claim_deadline: Timestamp::from_timestamp_millis(EXPIRY),
    };
    assert_eq!(
        w.reject(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher: v2,
                signatures: sign_voucher(&v2, 44),
            },
            Amount::zero(),
        ),
        ContractError::Inactive
    );
}

#[test]
fn measure_v2_entrypoint_nrg_and_ms_deadline_voucher_economics() {
    let mut w = world();
    let e_root = w
        .update(
            OWNER,
            "createRoot",
            &CreateRootParams {
                holder: addr(PRIMARY),
                scope: SCOPE_READ | SCOPE_ANALYZE,
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: true,
                evaluator: None,
                claim_grace_ms: 5_000,
            },
            Amount::from_ccd(100),
        )
        .expect("createRoot");
    let root: u64 = e_root.parse_return_value().expect("root id");

    let e_del = w
        .update(
            PRIMARY,
            "delegate",
            &DelegateParams {
                parent: root,
                holder: addr(DATA),
                scope: SCOPE_READ,
                budget: micro(60),
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: false,
                evaluator: Some(addr(EVALUATOR)),
                claim_grace_ms: 5_000,
            },
            Amount::zero(),
        )
        .expect("delegate");
    let child: u64 = e_del.parse_return_value().expect("child id");

    // Non-zero millisecond deadline (456ms) signed by evaluator and redeemed by worker!
    let voucher = SettlementVoucher {
        network_id: 2,
        contract: w.contract,
        mandate_id: child,
        operation: SCOPE_READ,
        cost: micro(25),
        receipt: [0x77; 32],
        evidence: [0x88; 32],
        claim_deadline: Timestamp::from_timestamp_millis(NOW + 10_456),
    };
    assert_eq!(voucher.signing_bytes().len(), 132);
    let e_voucher = w
        .update(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher,
                signatures: sign_voucher(&voucher, 44),
            },
            Amount::zero(),
        )
        .expect("settleWithVoucher with ms deadline");

    let e_revoke = w
        .update(OWNER, "revoke", &root, Amount::zero())
        .expect("revoke");
    w.chain
        .tick_block_time(Duration::from_millis(5_000))
        .expect("tick");
    let e_close_child = w
        .update(OWNER, "close", &child, Amount::zero())
        .expect("close child");
    let e_close_root = w
        .update(OWNER, "close", &root, Amount::zero())
        .expect("close root");

    println!(
        "V2_MEASURED_NRG: createRoot={} delegate={} settleWithVoucher={} revoke={} close_child={} close_root={}",
        e_root.energy_used.energy,
        e_del.energy_used.energy,
        e_voucher.energy_used.energy,
        e_revoke.energy_used.energy,
        e_close_child.energy_used.energy,
        e_close_root.energy_used.energy
    );

    assert!(e_root.energy_used.energy < 2_500);
    assert!(e_del.energy_used.energy < 2_500);
    assert!(e_voucher.energy_used.energy < 4_000);
    assert!(e_close_child.energy_used.energy < 2_500);
    assert!(e_close_root.energy_used.energy < 2_500);
    assert_eq!(w.balance(), Amount::zero());
}

#[test]
fn settlement_cannot_overspend_child_mandate_even_when_contract_holds_sibling_funds() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(100),
    );
    let child1 = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: addr(DATA),
            scope: SCOPE_READ,
            budget: micro(30),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: None,
            claim_grace_ms: 0,
        },
        Amount::zero(),
    );
    let _child2 = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: addr(ANALYSIS),
            scope: SCOPE_READ,
            budget: micro(70),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: None,
            claim_grace_ms: 0,
        },
        Amount::zero(),
    );
    // Contract holds 100 CCD total, so a transfer of 30.000001 CCD would succeed at
    // the Concordium balance level if per-mandate settlement accounting were weakened!
    assert_eq!(
        w.reject(
            EVALUATOR,
            "settle",
            &SettleParams {
                id: child1,
                operation: SCOPE_READ,
                cost: micro(30) + 1,
                receipt: [0x91; 32],
                evidence: [0x92; 32],
            },
            Amount::zero(),
        ),
        ContractError::BudgetExceeded
    );
    assert_eq!(w.mandate(child1).settled, 0);
    assert_eq!(w.balance().micro_ccd(), micro(100));
}

#[test]
fn multi_level_fanout_griefing_capped_at_max_open_descendants_per_root() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    // Create 5 intermediate children (5 open descendants), then fan out beneath them.
    let mut mids = Vec::new();
    for _ in 0..5 {
        let mid = w.id_of(
            PRIMARY,
            "delegate",
            &DelegateParams {
                parent: root,
                holder: addr(DATA),
                scope: SCOPE_READ,
                budget: micro(1),
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: true,
                evaluator: None,
                claim_grace_ms: 0,
            },
            Amount::zero(),
        );
        mids.push(mid);
    }
    // Fill remaining 123 open descendants across the 5 intermediate nodes (total = 128).
    let mut created = 5u32;
    let mut last_leaf = 0u64;
    'fill: for &mid in &mids {
        for _ in 0..MAX_CHILDREN_PER_MANDATE {
            if created == MAX_OPEN_DESCENDANTS_PER_ROOT {
                break 'fill;
            }
            last_leaf = w.id_of(
                DATA,
                "delegate",
                &DelegateParams {
                    parent: mid,
                    holder: addr(ANALYSIS),
                    scope: SCOPE_READ,
                    budget: MIN_MANDATE_BUDGET,
                    expires: Timestamp::from_timestamp_millis(EXPIRY),
                    delegable: false,
                    evaluator: None,
                    claim_grace_ms: 0,
                },
                Amount::zero(),
            );
            created += 1;
        }
    }
    assert_eq!(w.mandate(root).open_descendants, MAX_OPEN_DESCENDANTS_PER_ROOT);

    // The 129th open descendant is rejected even though `mids[4]` has < 32 direct children!
    assert_eq!(
        w.reject(
            DATA,
            "delegate",
            &DelegateParams {
                parent: mids[4],
                holder: addr(ANALYSIS),
                scope: SCOPE_READ,
                budget: MIN_MANDATE_BUDGET,
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: false,
                evaluator: None,
                claim_grace_ms: 0,
            },
            Amount::zero(),
        ),
        ContractError::ChildrenLimitExceeded
    );

    // Revoking and closing one leaf frees a slot on `root.open_descendants`.
    w.update(OWNER, "revoke", &last_leaf, Amount::zero())
        .expect("revoke leaf");
    w.update(OWNER, "close", &last_leaf, Amount::zero())
        .expect("close leaf");
    assert_eq!(
        w.mandate(root).open_descendants,
        MAX_OPEN_DESCENDANTS_PER_ROOT - 1
    );
}

#[test]
fn concordium_account_alias_canonicalization_blocks_duplicate_registration() {
    let mut w = world();
    let data_alias = addr(DATA).get_alias(7).expect("alias 7");
    assert_ne!(data_alias, addr(DATA));
    assert!(data_alias.is_alias(&addr(DATA)));

    // Registering a distinct alias of already-registered DATA is rejected as AlreadyRegistered.
    assert_eq!(
        w.reject(OWNER, "registerAgent", &data_alias, Amount::zero()),
        ContractError::AlreadyRegistered
    );

    // `isAgent` recognizes any alias of a registered account.
    let res = w
        .chain
        .contract_invoke(
            addr(OWNER),
            Address::Account(addr(OWNER)),
            Energy::from(10_000),
            UpdateContractPayload {
                amount: Amount::zero(),
                address: w.contract,
                receive_name: OwnedReceiveName::new_unchecked("mandate.isAgent".into()),
                message: OwnedParameter::from_serial(&data_alias).expect("param"),
            },
        )
        .expect("isAgent invoke");
    let ok: bool = res.parse_return_value().expect("bool");
    assert!(ok);

    // Delegating to an alias of registered DATA succeeds (canonical check).
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    let eval_alias = addr(EVALUATOR).get_alias(42).expect("eval alias");
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: data_alias,
            scope: SCOPE_READ,
            budget: micro(5),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: Some(eval_alias),
            claim_grace_ms: 0,
        },
        Amount::zero(),
    );
    assert_eq!(w.mandate(child).evaluator, addr(EVALUATOR));
}

#[test]
fn cross_network_voucher_replay_is_rejected() {
    let mut w = world();
    let root = w.id_of(
        OWNER,
        "createRoot",
        &root_params(SCOPE_READ, true),
        Amount::from_ccd(10),
    );
    let child = w.id_of(
        PRIMARY,
        "delegate",
        &DelegateParams {
            parent: root,
            holder: addr(DATA),
            scope: SCOPE_READ,
            budget: micro(5),
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: false,
            evaluator: None,
            claim_grace_ms: 0,
        },
        Amount::zero(),
    );
    // Voucher validly signed for mainnet (network_id = 1) at the EXACT same ContractAddress.
    let mainnet_voucher = SettlementVoucher {
        network_id: 1,
        contract: w.contract,
        mandate_id: child,
        operation: SCOPE_READ,
        cost: micro(2),
        receipt: [61u8; 32],
        evidence: [62u8; 32],
        claim_deadline: Timestamp::from_timestamp_millis(EXPIRY),
    };
    assert_eq!(
        w.reject(
            DATA,
            "settleWithVoucher",
            &SettleWithVoucherParams {
                voucher: mainnet_voucher,
                signatures: sign_voucher(&mainnet_voucher, 44),
            },
            Amount::zero(),
        ),
        ContractError::InvalidVoucher
    );
}
