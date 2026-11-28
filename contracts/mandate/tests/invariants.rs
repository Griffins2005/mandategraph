//! Integration tests against the compiled Wasm module.
//! Run with: cargo concordium test --out mandate.wasm.v1
use concordium_smart_contract_testing::*;
use concordium_std::Serial;
use mandate::*;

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

struct World {
    chain: Chain,
    contract: ContractAddress,
}

fn world_at(millis: u64) -> World {
    let mut chain = Chain::builder()
        .block_time(Timestamp::from_timestamp_millis(millis))
        .build()
        .expect("chain");
    for tag in 0..5 {
        chain.create_account(Account::new(addr(tag), Amount::from_ccd(10_000)));
    }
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

    fn mandate(&self, id: u64) -> Mandate {
        let invoke = self
            .chain
            .contract_invoke(
                addr(OWNER),
                Address::Account(addr(OWNER)),
                Energy::from(100_000),
                UpdateContractPayload {
                    amount: Amount::zero(),
                    address: self.contract,
                    receive_name: OwnedReceiveName::new_unchecked("mandate.getMandate".into()),
                    message: OwnedParameter::from_serial(&id).expect("id"),
                },
            )
            .expect("getMandate");
        invoke.parse_return_value().expect("mandate")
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
    }
}

fn micro(ccd: u64) -> u64 {
    ccd * 1_000_000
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
    assert_eq!(parent.spent, 0);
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
fn revoked_ancestor_blocks_descendants() {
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
fn settlement_pays_holder_once() {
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
    assert_eq!(w.mandate(child).spent, micro(25));
    assert_eq!(w.mandate(child).available().unwrap(), 0);
    // The parent reservation stays put. Descendant spend is not a second draw
    // on the root budget.
    assert_eq!(w.mandate(root).spent, 0);
    assert_eq!(w.mandate(root).allocated, micro(25));
    assert_eq!(w.balance(), Amount::from_ccd(75));
}

#[test]
fn holder_cannot_settle_and_failed_transfer_rolls_back() {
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
    assert_eq!(w.mandate(ghost).spent, 0);
    assert_eq!(w.balance(), Amount::from_ccd(10));
}

#[test]
fn close_refunds_unspent_ccd_and_keeps_earned_payment() {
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
    assert_eq!(parent.spent, micro(20));
    assert_eq!(parent.allocated, 0);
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
    assert_eq!(w.balance(), Amount::zero());
    let owner_after = w.chain.account_balance_available(addr(OWNER)).unwrap();
    assert!(owner_after > owner_before);
}

#[test]
fn depth_is_bounded() {
    let mut w = world();
    let mut parent = w.id_of(
        OWNER,
        "createRoot",
        &CreateRootParams {
            holder: addr(PRIMARY),
            scope: SCOPE_READ,
            expires: Timestamp::from_timestamp_millis(EXPIRY),
            delegable: true,
        },
        Amount::from_micro_ccd(100),
    );
    for _ in 0..(MAX_DEPTH - 1) {
        parent = w.id_of(
            PRIMARY,
            "delegate",
            &DelegateParams {
                parent,
                holder: addr(PRIMARY),
                scope: SCOPE_READ,
                budget: 1,
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: true,
            },
            Amount::zero(),
        );
    }
    assert_eq!(
        w.reject(
            PRIMARY,
            "delegate",
            &DelegateParams {
                parent,
                holder: addr(PRIMARY),
                scope: SCOPE_READ,
                budget: 1,
                expires: Timestamp::from_timestamp_millis(EXPIRY),
                delegable: true,
            },
            Amount::zero(),
        ),
        ContractError::DepthExceeded
    );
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
