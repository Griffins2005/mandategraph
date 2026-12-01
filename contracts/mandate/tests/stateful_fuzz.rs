//! Stateful differential fuzzer directly against the compiled Wasm module.
//!
//! Runs hundreds of randomized multi-actor action sequences across arbitrary
//! depth-8 delegation DAGs, revocations with grace windows, direct and
//! cryptographic voucher settlements, time ticks, and bottom-up closures.
//! After every single transition it checks:
//!   1. Exact 1-to-1 return & error equivalence against a pure reference oracle.
//!   2. Exact state equality for every mandate and global Totals.
//!   3. Global conservation: contract_balance == total_funded - total_settled - total_refunded.
//!   4. Open-tree conservation and child allocation/counter reconciliation.
//!   5. Authority monotonicity (scope, expiry, claim_grace_ms, depth <= 8).
//!   6. Eventual full reclamation back to 0 CCD once time passes max expiry.
use concordium_smart_contract_testing::*;
use ed25519_dalek::Signer as _;
use concordium_std::{
    from_bytes, AccountSignatures, CredentialSignatures, Signature, SignatureEd25519,
};
use mandate::*;
use std::collections::{BTreeMap, BTreeSet};

const WASM: &str = "mandate.wasm.v1";
const OWNER: u8 = 0;
const EVALUATOR_A: u8 = 4;
const EVALUATOR_B: u8 = 5;
const ACTORS: [u8; 6] = [0, 1, 2, 3, 4, 5];

fn addr(tag: u8) -> AccountAddress {
    let mut bytes = [0u8; 32];
    bytes[0] = tag;
    AccountAddress(bytes)
}

fn seed_for(tag: u8) -> u8 {
    tag.wrapping_mul(17).wrapping_add(11)
}

fn account_with_key(tag: u8) -> Account {
    let sk = ed25519::SigningKey::from_bytes(&[seed_for(tag); 32]);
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
        AccountBalance::new(Amount::from_ccd(100_000), Amount::zero(), Amount::zero())
            .expect("balance"),
        AccountAccessStructure {
            threshold: AccountThreshold::try_from(1u8).expect("threshold"),
            keys: creds,
        },
    )
}

fn sign_voucher(voucher: &SettlementVoucher, signer_tag: u8) -> AccountSignatures {
    let sk = ed25519::SigningKey::from_bytes(&[seed_for(signer_tag); 32]);
    let raw = sk.try_sign(&voucher.signing_bytes()).expect("sign").to_bytes();
    let mut key_sigs = BTreeMap::new();
    key_sigs.insert(0u8, Signature::Ed25519(SignatureEd25519(raw)));
    let mut cred_sigs = BTreeMap::new();
    cred_sigs.insert(0u8, CredentialSignatures { sigs: key_sigs });
    AccountSignatures { sigs: cred_sigs }
}

/// Deterministic xorshift64* PRNG so any failure seed is 100% reproducible.
struct Rng(u64);

impl Rng {
    fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    fn range(&mut self, upper: usize) -> usize {
        (self.next_u64() as usize) % upper
    }

    fn bool(&mut self) -> bool {
        self.next_u64() & 1 == 1
    }
}

/// Pure in-memory reference oracle derived directly from docs/spec.md.
struct Oracle {
    contract: ContractAddress,
    owner: AccountAddress,
    default_evaluator: AccountAddress,
    next_id: u64,
    total_funded: u64,
    total_settled: u64,
    total_refunded: u64,
    mandates: BTreeMap<u64, Mandate>,
    agents: BTreeSet<AccountAddress>,
    receipts: BTreeSet<[u8; 32]>,
    now_ms: u64,
}

impl Oracle {
    fn new(contract: ContractAddress, now_ms: u64) -> Self {
        Self {
            contract,
            owner: addr(OWNER),
            default_evaluator: addr(EVALUATOR_A),
            next_id: 1,
            total_funded: 0,
            total_settled: 0,
            total_refunded: 0,
            mandates: BTreeMap::new(),
            agents: BTreeSet::new(),
            receipts: BTreeSet::new(),
            now_ms,
        }
    }

    fn depth(&self, id: u64) -> Result<u8, ContractError> {
        let mut cur = id;
        let mut d = 0u8;
        loop {
            let m = self.mandates.get(&cur).ok_or(ContractError::UnknownMandate)?;
            d = d.checked_add(1).ok_or(ContractError::DepthExceeded)?;
            if d > MAX_DEPTH {
                return Err(ContractError::DepthExceeded);
            }
            match m.parent {
                Some(p) => cur = p,
                None => return Ok(d),
            }
        }
    }

    fn settlement_ended(&self, m: &Mandate) -> bool {
        if m.closed || m.expires.millis <= self.now_ms {
            return true;
        }
        if let Some(rev) = m.revoked_at {
            if self.now_ms >= rev.millis.saturating_add(m.claim_grace_ms) {
                return true;
            }
        }
        false
    }

    fn delegation_active(&self, id: u64) -> Result<(Mandate, u8, u64), ContractError> {
        let mut cur = id;
        let mut d = 0u8;
        loop {
            let m = self.mandates.get(&cur).ok_or(ContractError::UnknownMandate)?;
            if m.closed || m.revoked_at.is_some() || m.expires.millis <= self.now_ms {
                return Err(ContractError::Inactive);
            }
            d += 1;
            if d > MAX_DEPTH {
                return Err(ContractError::DepthExceeded);
            }
            match m.parent {
                Some(p) => cur = p,
                None => return Ok((*self.mandates.get(&id).unwrap(), d, cur)),
            }
        }
    }

    fn root_of(&self, id: u64) -> u64 {
        let mut cur = id;
        while let Some(p) = self.mandates.get(&cur).and_then(|m| m.parent) {
            cur = p;
        }
        cur
    }

    fn settlement_active(&self, id: u64) -> Result<Mandate, ContractError> {
        let mut cur = id;
        let mut d = 0u8;
        loop {
            let m = self.mandates.get(&cur).ok_or(ContractError::UnknownMandate)?;
            if self.settlement_ended(m) {
                return Err(ContractError::Inactive);
            }
            d += 1;
            if d > MAX_DEPTH {
                return Err(ContractError::DepthExceeded);
            }
            match m.parent {
                Some(p) => cur = p,
                None => return Ok(*self.mandates.get(&id).unwrap()),
            }
        }
    }

    fn register_agent(&mut self, sender: AccountAddress, agent: AccountAddress) -> Result<(), ContractError> {
        if sender != self.owner {
            return Err(ContractError::OwnerRequired);
        }
        if !self.agents.insert(agent) {
            return Err(ContractError::AlreadyRegistered);
        }
        Ok(())
    }

    fn create_root(
        &mut self,
        sender: AccountAddress,
        params: &CreateRootParams,
        budget: u64,
    ) -> Result<u64, ContractError> {
        if sender != self.owner {
            return Err(ContractError::OwnerRequired);
        }
        if budget == 0 {
            return Err(ContractError::InvalidAmount);
        }
        if budget < MIN_MANDATE_BUDGET {
            return Err(ContractError::BelowMinimumBudget);
        }
        if !self.agents.contains(&params.holder) {
            return Err(ContractError::UnknownAgent);
        }
        if params.scope == 0 {
            return Err(ContractError::InvalidScope);
        }
        if params.expires.millis <= self.now_ms {
            return Err(ContractError::InvalidExpiration);
        }
        if params.claim_grace_ms > MAX_CLAIM_GRACE_MS {
            return Err(ContractError::InvalidClaimGrace);
        }
        let id = self.next_id;
        self.next_id += 1;
        self.total_funded += budget;
        self.mandates.insert(
            id,
            Mandate {
                parent: None,
                issuer: sender,
                holder: params.holder,
                evaluator: params.evaluator.unwrap_or(self.default_evaluator),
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
        Ok(id)
    }

    fn delegate(
        &mut self,
        sender: AccountAddress,
        params: &DelegateParams,
    ) -> Result<u64, ContractError> {
        let (parent, depth, root_id) = self.delegation_active(params.parent)?;
        if sender != parent.holder {
            return Err(ContractError::Unauthorized);
        }
        if !parent.delegable {
            return Err(ContractError::DelegationDisabled);
        }
        if depth >= MAX_DEPTH {
            return Err(ContractError::DepthExceeded);
        }
        if parent.active_children >= MAX_CHILDREN_PER_MANDATE {
            return Err(ContractError::ChildrenLimitExceeded);
        }
        if self.mandates[&root_id].open_descendants >= MAX_OPEN_DESCENDANTS_PER_ROOT {
            return Err(ContractError::ChildrenLimitExceeded);
        }
        if !self.agents.contains(&params.holder) {
            return Err(ContractError::UnknownAgent);
        }
        if params.scope == 0 || (params.scope & parent.scope) != params.scope {
            return Err(ContractError::ScopeEscalation);
        }
        if params.expires.millis <= self.now_ms {
            return Err(ContractError::InvalidExpiration);
        }
        if params.expires > parent.expires {
            return Err(ContractError::ExpirationEscalation);
        }
        if params.claim_grace_ms > parent.claim_grace_ms {
            return Err(ContractError::InvalidClaimGrace);
        }
        if params.budget == 0 {
            return Err(ContractError::InvalidAmount);
        }
        if params.budget < MIN_MANDATE_BUDGET {
            return Err(ContractError::BelowMinimumBudget);
        }
        if params.budget > parent.available()? {
            return Err(ContractError::BudgetExceeded);
        }
    if let Some(ev) = params.evaluator {
        if ev != parent.evaluator {
            return Err(ContractError::Unauthorized);
        }
    }
    let p = self.mandates.get_mut(&params.parent).unwrap();
        p.active_children += 1;
        p.allocated += params.budget;
        self.mandates.get_mut(&root_id).unwrap().open_descendants += 1;
        let id = self.next_id;
        self.next_id += 1;
        self.mandates.insert(
            id,
            Mandate {
                parent: Some(params.parent),
                issuer: sender,
                holder: params.holder,
                evaluator: parent.evaluator,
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
        Ok(id)
    }

    fn apply_settle(
        &mut self,
        m: Mandate,
        id: u64,
        op: u32,
        cost: u64,
        receipt: [u8; 32],
        evidence: [u8; 32],
    ) -> Result<(), ContractError> {
        if cost == 0 {
            return Err(ContractError::InvalidAmount);
        }
        if receipt == [0u8; 32] || evidence == [0u8; 32] {
            return Err(ContractError::InvalidReceipt);
        }
        if self.receipts.contains(&receipt) {
            return Err(ContractError::DuplicateReceipt);
        }
        if op == 0 || (op & m.scope) != op {
            return Err(ContractError::ScopeEscalation);
        }
        if cost > m.available()? {
            return Err(ContractError::BudgetExceeded);
        }
        self.mandates.get_mut(&id).unwrap().settled += cost;
        self.receipts.insert(receipt);
        self.total_settled += cost;
        Ok(())
    }

    fn settle(&mut self, sender: AccountAddress, params: &SettleParams) -> Result<(), ContractError> {
        let m = self.settlement_active(params.id)?;
        if sender != m.evaluator {
            return Err(ContractError::EvaluatorRequired);
        }
        self.apply_settle(m, params.id, params.operation, params.cost, params.receipt, params.evidence)
    }

    fn settle_with_voucher(
        &mut self,
        sender: AccountAddress,
        voucher: &SettlementVoucher,
        signer: AccountAddress,
    ) -> Result<(), ContractError> {
        if voucher.network_id != 2 || voucher.contract != self.contract {
            return Err(ContractError::InvalidVoucher);
        }
        if self.now_ms > voucher.claim_deadline.millis {
            return Err(ContractError::VoucherExpired);
        }
        let m = self.settlement_active(voucher.mandate_id)?;
        if sender != m.holder && sender != m.evaluator {
            return Err(ContractError::Unauthorized);
        }
        if signer != m.evaluator {
            return Err(ContractError::InvalidSignature);
        }
        self.apply_settle(
            m,
            voucher.mandate_id,
            voucher.operation,
            voucher.cost,
            voucher.receipt,
            voucher.evidence,
        )
    }

    fn revoke(&mut self, sender: AccountAddress, id: u64) -> Result<(), ContractError> {
        let m = *self.mandates.get(&id).ok_or(ContractError::UnknownMandate)?;
        if sender != self.owner && sender != m.issuer {
            return Err(ContractError::Unauthorized);
        }
        if m.revoked_at.is_some() || m.closed {
            return Err(ContractError::AlreadyRevoked);
        }
        self.mandates.get_mut(&id).unwrap().revoked_at = Some(Timestamp::from_timestamp_millis(self.now_ms));
        Ok(())
    }

    fn close(&mut self, sender: AccountAddress, id: u64) -> Result<(), ContractError> {
        let m = *self.mandates.get(&id).ok_or(ContractError::UnknownMandate)?;
        if sender != self.owner && sender != m.issuer {
            return Err(ContractError::Unauthorized);
        }
        if m.closed {
            return Err(ContractError::AlreadyRevoked);
        }
        if m.allocated != 0 || m.active_children != 0 {
            return Err(ContractError::ChildrenOutstanding);
        }
        if self.settlement_active(id).is_ok() {
            return Err(ContractError::NotClosable);
        }
        let released = m.available()?;
        if let Some(pid) = m.parent {
            let root_id = self.root_of(id);
            let p = self.mandates.get_mut(&pid).unwrap();
            p.active_children -= 1;
            p.allocated -= m.budget;
            p.settled += m.settled;
            self.mandates.get_mut(&root_id).unwrap().open_descendants -= 1;
            self.mandates.get_mut(&id).unwrap().closed = true;
        } else {
            let r = self.mandates.get_mut(&id).unwrap();
            r.refunded += released;
            r.closed = true;
            self.total_refunded += released;
        }
        Ok(())
    }
}

fn check_invariants(chain: &Chain, contract: ContractAddress, oracle: &Oracle, seed: u64, step: usize) {
    let balance = chain.contract_balance(contract).expect("balance").micro_ccd();

    // Query getTotals from Wasm and verify exact match + global conservation.
    let totals: Totals = chain
        .contract_invoke(
            addr(OWNER),
            Address::Account(addr(OWNER)),
            Energy::from(100_000),
            UpdateContractPayload {
                amount: Amount::zero(),
                address: contract,
                receive_name: OwnedReceiveName::new_unchecked("mandate.getTotals".into()),
                message: OwnedParameter::empty(),
            },
        )
        .expect("getTotals")
        .parse_return_value()
        .expect("totals");

    assert_eq!(totals.total_funded, oracle.total_funded, "seed={seed} step={step}");
    assert_eq!(totals.total_settled, oracle.total_settled, "seed={seed} step={step}");
    assert_eq!(totals.total_refunded, oracle.total_refunded, "seed={seed} step={step}");
    assert_eq!(totals.balance, balance, "seed={seed} step={step}");
    assert_eq!(
        totals.total_funded - totals.total_settled - totals.total_refunded,
        balance,
        "global conservation violated at seed={seed} step={step}"
    );

    // Check every mandate in Wasm equals oracle + satisfies local & tree invariants.
    let mut open_settled_sum = 0u64;
    let mut closed_root_settled_sum = 0u64;
    let mut root_net_sum = 0u64;

    for (&id, expected) in &oracle.mandates {
        let actual: Mandate = chain
            .contract_invoke(
                addr(OWNER),
                Address::Account(addr(OWNER)),
                Energy::from(100_000),
                UpdateContractPayload {
                    amount: Amount::zero(),
                    address: contract,
                    receive_name: OwnedReceiveName::new_unchecked("mandate.getMandate".into()),
                    message: OwnedParameter::from_serial(&id).unwrap(),
                },
            )
            .expect("getMandate")
            .parse_return_value()
            .expect("mandate");
        assert_eq!(actual, *expected, "mandate {id} drifted at seed={seed} step={step}");
        assert!(actual.budget >= MIN_MANDATE_BUDGET);
        assert!(actual.active_children <= MAX_CHILDREN_PER_MANDATE);
        assert!(actual.settled + actual.refunded + actual.allocated <= actual.budget);

        // Child allocation & active_children reconciliation.
        let (child_count, child_budget): (u16, u64) = oracle
            .mandates
            .values()
            .filter(|c| c.parent == Some(id) && !c.closed)
            .fold((0u16, 0u64), |(cnt, sum), c| (cnt + 1, sum + c.budget));
        assert_eq!(actual.active_children, child_count, "active_children mismatch on {id}");
        assert_eq!(actual.allocated, child_budget, "allocated mismatch on {id}");

        if let Some(pid) = actual.parent {
            let parent = oracle.mandates.get(&pid).unwrap();
            assert_ne!(actual.scope, 0);
            assert_eq!(actual.scope & parent.scope, actual.scope);
            assert!(actual.expires <= parent.expires);
            assert!(actual.claim_grace_ms <= parent.claim_grace_ms);
            assert_eq!(actual.evaluator, parent.evaluator);
            assert!(oracle.depth(id).unwrap() <= MAX_DEPTH);
        } else {
            root_net_sum += actual.budget - actual.refunded;
            let open_desc = oracle
                .mandates
                .iter()
                .filter(|(&other_id, c)| c.parent.is_some() && !c.closed && oracle.root_of(other_id) == id)
                .count() as u32;
            assert_eq!(actual.open_descendants, open_desc, "open_descendants mismatch on root {id}");
            assert!(actual.open_descendants <= MAX_OPEN_DESCENDANTS_PER_ROOT);
            if actual.closed {
                assert_eq!(actual.allocated, 0);
                assert_eq!(actual.active_children, 0);
                assert_eq!(actual.open_descendants, 0);
                assert_eq!(actual.settled + actual.refunded, actual.budget);
                closed_root_settled_sum += actual.settled;
            }
        }
        if !actual.closed {
            open_settled_sum += actual.settled;
        }
    }

    // Open-tree conservation equation from docs/spec.md section 4.3.
    assert_eq!(
        root_net_sum - open_settled_sum - closed_root_settled_sum,
        balance,
        "open-tree conservation failed at seed={seed} step={step}"
    );
}

#[test]
fn stateful_differential_wasm_fuzz() {
    let module = module_load_v1(WASM).expect("wasm module");

    // 160 independent randomized multi-actor traces x 45 steps = 7,200+ Wasm mutations
    // plus full bottom-up reclamation on every trace.
    for seed in 1u64..=160 {
        let mut rng = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15));
        let start_ms = 10_000u64;
        let mut chain = Chain::builder()
            .block_time(Timestamp::from_timestamp_millis(start_ms))
            .build()
            .expect("chain");
        for tag in ACTORS {
            chain.create_account(account_with_key(tag));
        }
        let dep = chain
            .module_deploy_v1(Signer::with_one_key(), addr(OWNER), module.clone())
            .expect("deploy");
        let init = chain
            .contract_init(
                Signer::with_one_key(),
                addr(OWNER),
                Energy::from(100_000),
                InitContractPayload {
                    mod_ref: dep.module_reference,
                    init_name: OwnedContractName::new_unchecked("init_mandate".into()),
                    param: OwnedParameter::from_serial(&InitParams {
                        evaluator: addr(EVALUATOR_A),
                        network_id: 2,
                    })
                    .unwrap(),
                    amount: Amount::zero(),
                },
            )
            .expect("init");
        let contract = init.contract_address;
        let mut oracle = Oracle::new(contract, start_ms);
        let mut receipt_counter = 1u64;

        // Register initial agents 1, 2, 3.
        for tag in [1u8, 2u8, 3u8] {
            oracle.register_agent(addr(OWNER), addr(tag)).unwrap();
            chain
                .contract_update(
                    Signer::with_one_key(),
                    addr(OWNER),
                    Address::Account(addr(OWNER)),
                    Energy::from(100_000),
                    UpdateContractPayload {
                        amount: Amount::zero(),
                        address: contract,
                        receive_name: OwnedReceiveName::new_unchecked("mandate.registerAgent".into()),
                        message: OwnedParameter::from_serial(&addr(tag)).unwrap(),
                    },
                )
                .expect("register");
        }

        for step in 0..45 {
            let op = rng.range(8);
            match op {
                // 0: registerAgent (including unauthorized / duplicate attempts)
                0 => {
                    let sender = ACTORS[rng.range(ACTORS.len())];
                    let agent = ACTORS[rng.range(ACTORS.len())];
                    let exp = oracle.register_agent(addr(sender), addr(agent));
                    let res = chain.contract_update(
                        Signer::with_one_key(),
                        addr(sender),
                        Address::Account(addr(sender)),
                        Energy::from(100_000),
                        UpdateContractPayload {
                            amount: Amount::zero(),
                            address: contract,
                            receive_name: OwnedReceiveName::new_unchecked("mandate.registerAgent".into()),
                            message: OwnedParameter::from_serial(&addr(agent)).unwrap(),
                        },
                    );
                    assert_result_eq(res, exp, seed, step, "registerAgent");
                }
                // 1: createRoot
                1 => {
                    let sender = if rng.range(5) == 0 { ACTORS[rng.range(ACTORS.len())] } else { OWNER };
                    let holder = ACTORS[rng.range(ACTORS.len())];
                    let scope = (rng.range(4)) as u32;
                    let budget = if rng.range(6) == 0 {
                        (rng.range(1200)) as u64
                    } else {
                        ((rng.range(50) + 1) as u64) * 100_000
                    };
                    let expires = oracle.now_ms + ((rng.range(25) as u64) * 500);
                    let grace = if rng.range(8) == 0 {
                        MAX_CLAIM_GRACE_MS + 1
                    } else {
                        (rng.range(4) as u64) * 1_000
                    };
                    let evaluator = match rng.range(3) {
                        0 => None,
                        1 => Some(addr(EVALUATOR_A)),
                        _ => Some(addr(EVALUATOR_B)),
                    };
                    let params = CreateRootParams {
                        holder: addr(holder),
                        scope,
                        expires: Timestamp::from_timestamp_millis(expires),
                        delegable: rng.bool() || true,
                        evaluator,
                        claim_grace_ms: grace,
                    };
                    let exp = oracle.create_root(addr(sender), &params, budget);
                    let res = chain.contract_update(
                        Signer::with_one_key(),
                        addr(sender),
                        Address::Account(addr(sender)),
                        Energy::from(100_000),
                        UpdateContractPayload {
                            amount: Amount::from_micro_ccd(budget),
                            address: contract,
                            receive_name: OwnedReceiveName::new_unchecked("mandate.createRoot".into()),
                            message: OwnedParameter::from_serial(&params).unwrap(),
                        },
                    );
                    assert_id_result_eq(res, exp, seed, step, "createRoot");
                }
                // 2: delegate
                2 => {
                    if oracle.mandates.is_empty() {
                        continue;
                    }
                    let ids: Vec<u64> = oracle.mandates.keys().copied().collect();
                    let parent_id = ids[rng.range(ids.len())];
                    let parent = oracle.mandates[&parent_id];
                    let sender = if rng.range(5) == 0 {
                        ACTORS[rng.range(ACTORS.len())]
                    } else {
                        parent.holder.0[0]
                    };
                    let holder = ACTORS[rng.range(ACTORS.len())];
                    let scope = match rng.range(4) {
                        0 => SCOPE_READ,
                        1 => SCOPE_ANALYZE,
                        2 => SCOPE_READ | SCOPE_ANALYZE,
                        _ => 0,
                    };
                    let avail = parent.available().unwrap_or(0);
                    let budget = if avail >= MIN_MANDATE_BUDGET && rng.range(4) != 0 {
                        MIN_MANDATE_BUDGET + (rng.next_u64() % (avail - MIN_MANDATE_BUDGET + 1))
                    } else {
                        (rng.range(500_000)) as u64
                    };
                    let expires = if rng.range(6) == 0 {
                        parent.expires.millis + 100
                    } else {
                        parent.expires.millis
                    };
                    let grace = if rng.range(6) == 0 {
                        parent.claim_grace_ms + 1
                    } else {
                        parent.claim_grace_ms
                    };
                    let evaluator = if rng.range(3) == 0 {
                        Some(addr(EVALUATOR_B))
                    } else {
                        None
                    };
                    let params = DelegateParams {
                        parent: parent_id,
                        holder: addr(holder),
                        scope,
                        budget,
                        expires: Timestamp::from_timestamp_millis(expires),
                        delegable: rng.bool(),
                        evaluator,
                        claim_grace_ms: grace,
                    };
                    let exp = oracle.delegate(addr(sender), &params);
                    let res = chain.contract_update(
                        Signer::with_one_key(),
                        addr(sender),
                        Address::Account(addr(sender)),
                        Energy::from(100_000),
                        UpdateContractPayload {
                            amount: Amount::zero(),
                            address: contract,
                            receive_name: OwnedReceiveName::new_unchecked("mandate.delegate".into()),
                            message: OwnedParameter::from_serial(&params).unwrap(),
                        },
                    );
                    assert_id_result_eq(res, exp, seed, step, "delegate");
                }
                // 3: direct settle
                3 => {
                    if oracle.mandates.is_empty() {
                        continue;
                    }
                    let ids: Vec<u64> = oracle.mandates.keys().copied().collect();
                    let id = ids[rng.range(ids.len())];
                    let m = oracle.mandates[&id];
                    let sender = if rng.range(5) == 0 {
                        ACTORS[rng.range(ACTORS.len())]
                    } else {
                        m.evaluator.0[0]
                    };
                    let avail = m.available().unwrap_or(0);
                    let cost = if avail > 0 && rng.range(4) != 0 {
                        1 + (rng.next_u64() % avail)
                    } else {
                        avail + 10
                    };
                    let mut receipt = [0u8; 32];
                    if rng.range(8) != 0 {
                        let tag = if rng.range(7) == 0 && receipt_counter > 1 {
                            receipt_counter - 1
                        } else {
                            let v = receipt_counter;
                            receipt_counter += 1;
                            v
                        };
                        receipt[..8].copy_from_slice(&tag.to_le_bytes());
                    }
                    let mut evidence = [1u8; 32];
                    evidence[..8].copy_from_slice(&receipt[..8]);
                    let params = SettleParams {
                        id,
                        operation: if rng.bool() { SCOPE_READ } else { SCOPE_ANALYZE },
                        cost,
                        receipt,
                        evidence,
                    };
                    let exp = oracle.settle(addr(sender), &params);
                    let res = chain.contract_update(
                        Signer::with_one_key(),
                        addr(sender),
                        Address::Account(addr(sender)),
                        Energy::from(100_000),
                        UpdateContractPayload {
                            amount: Amount::zero(),
                            address: contract,
                            receive_name: OwnedReceiveName::new_unchecked("mandate.settle".into()),
                            message: OwnedParameter::from_serial(&params).unwrap(),
                        },
                    );
                    assert_result_eq(res, exp, seed, step, "settle");
                }
                // 4: settleWithVoucher (holder submits real Ed25519 signature)
                4 => {
                    if oracle.mandates.is_empty() {
                        continue;
                    }
                    let ids: Vec<u64> = oracle.mandates.keys().copied().collect();
                    let id = ids[rng.range(ids.len())];
                    let m = oracle.mandates[&id];
                    let sender = if rng.range(6) == 0 {
                        ACTORS[rng.range(ACTORS.len())]
                    } else {
                        m.holder.0[0]
                    };
                    let signer = if rng.range(5) == 0 {
                        ACTORS[rng.range(ACTORS.len())]
                    } else {
                        m.evaluator.0[0]
                    };
                    let avail = m.available().unwrap_or(0);
                    let cost = if avail > 0 && rng.range(4) != 0 {
                        1 + (rng.next_u64() % avail)
                    } else {
                        avail + 10
                    };
                    let tag = receipt_counter;
                    receipt_counter += 1;
                    let mut receipt = [0u8; 32];
                    receipt[..8].copy_from_slice(&tag.to_le_bytes());
                    let mut evidence = [2u8; 32];
                    evidence[..8].copy_from_slice(&tag.to_le_bytes());
                    let deadline = if rng.range(7) == 0 {
                        oracle.now_ms.saturating_sub(1)
                    } else {
                        oracle.now_ms + 5_000
                    };
                    let target_contract = if rng.range(9) == 0 {
                        ContractAddress::new(contract.index + 9, 0)
                    } else {
                        contract
                    };
                    let target_network = if rng.range(11) == 0 { 1 } else { 2 };
                    let voucher = SettlementVoucher {
                        network_id: target_network,
                        contract: target_contract,
                        mandate_id: id,
                        operation: if rng.bool() { SCOPE_READ } else { SCOPE_ANALYZE },
                        cost,
                        receipt,
                        evidence,
                        claim_deadline: Timestamp::from_timestamp_millis(deadline),
                    };
                    let sigs = sign_voucher(&voucher, signer);
                    let exp = oracle.settle_with_voucher(addr(sender), &voucher, addr(signer));
                    let res = chain.contract_update(
                        Signer::with_one_key(),
                        addr(sender),
                        Address::Account(addr(sender)),
                        Energy::from(100_000),
                        UpdateContractPayload {
                            amount: Amount::zero(),
                            address: contract,
                            receive_name: OwnedReceiveName::new_unchecked(
                                "mandate.settleWithVoucher".into(),
                            ),
                            message: OwnedParameter::from_serial(&SettleWithVoucherParams {
                                voucher,
                                signatures: sigs,
                            })
                            .unwrap(),
                        },
                    );
                    assert_result_eq(res, exp, seed, step, "settleWithVoucher");
                }
                // 5: revoke
                5 => {
                    if oracle.mandates.is_empty() {
                        continue;
                    }
                    let ids: Vec<u64> = oracle.mandates.keys().copied().collect();
                    let id = ids[rng.range(ids.len())];
                    let sender = if rng.range(4) == 0 {
                        ACTORS[rng.range(ACTORS.len())]
                    } else {
                        OWNER
                    };
                    let exp = oracle.revoke(addr(sender), id);
                    let res = chain.contract_update(
                        Signer::with_one_key(),
                        addr(sender),
                        Address::Account(addr(sender)),
                        Energy::from(100_000),
                        UpdateContractPayload {
                            amount: Amount::zero(),
                            address: contract,
                            receive_name: OwnedReceiveName::new_unchecked("mandate.revoke".into()),
                            message: OwnedParameter::from_serial(&id).unwrap(),
                        },
                    );
                    assert_result_eq(res, exp, seed, step, "revoke");
                }
                // 6: close
                6 => {
                    if oracle.mandates.is_empty() {
                        continue;
                    }
                    let ids: Vec<u64> = oracle.mandates.keys().copied().collect();
                    let id = ids[rng.range(ids.len())];
                    let sender = if rng.range(4) == 0 {
                        ACTORS[rng.range(ACTORS.len())]
                    } else {
                        OWNER
                    };
                    let exp = oracle.close(addr(sender), id);
                    let res = chain.contract_update(
                        Signer::with_one_key(),
                        addr(sender),
                        Address::Account(addr(sender)),
                        Energy::from(100_000),
                        UpdateContractPayload {
                            amount: Amount::zero(),
                            address: contract,
                            receive_name: OwnedReceiveName::new_unchecked("mandate.close".into()),
                            message: OwnedParameter::from_serial(&id).unwrap(),
                        },
                    );
                    assert_result_eq(res, exp, seed, step, "close");
                }
                // 7: advance block time
                _ => {
                    let delta = ((rng.range(6) + 1) as u64) * 500;
                    chain
                        .tick_block_time(Duration::from_millis(delta))
                        .expect("tick");
                    oracle.now_ms += delta;
                }
            }

            check_invariants(&chain, contract, &oracle, seed, step);
        }

        // Liveness check (docs/spec.md section 4.8): advance past all expiries + grace,
        // close every open mandate bottom-up, and assert contract balance returns to 0.
        let max_end = oracle
            .mandates
            .values()
            .map(|m| m.expires.millis.saturating_add(m.claim_grace_ms))
            .max()
            .unwrap_or(oracle.now_ms);
        if max_end >= oracle.now_ms {
            let delta = max_end - oracle.now_ms + 1;
            chain
                .tick_block_time(Duration::from_millis(delta))
                .expect("advance to end");
            oracle.now_ms += delta;
        }
        // Close deepest nodes first (higher id is always a descendant of lower id).
        let open_ids: Vec<u64> = oracle
            .mandates
            .iter()
            .rev()
            .filter(|(_, m)| !m.closed)
            .map(|(&id, _)| id)
            .collect();
        for id in open_ids {
            oracle.close(addr(OWNER), id).expect("oracle final close");
            let res = chain
                .contract_update(
                    Signer::with_one_key(),
                    addr(OWNER),
                    Address::Account(addr(OWNER)),
                    Energy::from(100_000),
                    UpdateContractPayload {
                        amount: Amount::zero(),
                        address: contract,
                        receive_name: OwnedReceiveName::new_unchecked("mandate.close".into()),
                        message: OwnedParameter::from_serial(&id).unwrap(),
                    },
                )
                .unwrap_or_else(|e| panic!("seed={seed} final close id={id} failed: {e:?}"));
            // Verify every emitted event decodes cleanly against Event schema.
            for (_, events) in res.events() {
                for raw in events {
                    let _: Event = from_bytes(raw.as_ref()).expect("valid Event schema");
                }
            }
        }
        check_invariants(&chain, contract, &oracle, seed, 999);
        assert_eq!(
            chain.contract_balance(contract).unwrap(),
            Amount::zero(),
            "seed={seed}: contract balance did not reclaim to 0 CCD"
        );
    }
}

fn assert_result_eq(
    res: Result<ContractInvokeSuccess, ContractInvokeError>,
    exp: Result<(), ContractError>,
    seed: u64,
    step: usize,
    op: &str,
) {
    match (res, exp) {
        (Ok(ok), Ok(())) => {
            for (_, events) in ok.events() {
                for raw in events {
                    let _: Event = from_bytes(raw.as_ref()).expect("Event decode");
                }
            }
        }
        (Err(err), Err(expected)) => {
            let actual: ContractError = err
                .parse_return_value()
                .unwrap_or_else(|_| panic!("seed={seed} step={step} {op} unparseable error: {err:?}"));
            assert_eq!(actual, expected, "seed={seed} step={step} {op} error mismatch");
        }
        (Ok(_), Err(expected)) => {
            panic!("seed={seed} step={step} {op} succeeded in Wasm, oracle expected {expected:?}");
        }
        (Err(err), Ok(())) => {
            panic!("seed={seed} step={step} {op} failed in Wasm ({err:?}), oracle expected Ok");
        }
    }
}

fn assert_id_result_eq(
    res: Result<ContractInvokeSuccess, ContractInvokeError>,
    exp: Result<u64, ContractError>,
    seed: u64,
    step: usize,
    op: &str,
) {
    match (res, exp) {
        (Ok(ok), Ok(expected_id)) => {
            let actual_id: u64 = ok.parse_return_value().expect("u64 id");
            assert_eq!(actual_id, expected_id, "seed={seed} step={step} {op} id mismatch");
            for (_, events) in ok.events() {
                for raw in events {
                    let _: Event = from_bytes(raw.as_ref()).expect("Event decode");
                }
            }
        }
        (Err(err), Err(expected)) => {
            let actual: ContractError = err
                .parse_return_value()
                .unwrap_or_else(|_| panic!("seed={seed} step={step} {op} unparseable error: {err:?}"));
            assert_eq!(actual, expected, "seed={seed} step={step} {op} error mismatch");
        }
        (Ok(_), Err(expected)) => {
            panic!("seed={seed} step={step} {op} succeeded in Wasm, oracle expected {expected:?}");
        }
        (Err(err), Ok(_)) => {
            panic!("seed={seed} step={step} {op} failed in Wasm ({err:?}), oracle expected Ok");
        }
    }
}
