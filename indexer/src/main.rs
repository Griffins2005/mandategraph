//! Raw Concordium gRPC v2 event-sourced indexer & verifier for MandateGraph.
//!
//! Connects directly to a Concordium node's gRPC v2 interface (no `concordium-client`
//! subprocess, no `schema.bin`, no CLI stdout regexes) and provides:
//! - `snapshot`: pinned finalized-block state read via `GetInstanceInfo` + `InvokeInstance`
//! - `replay`: dynamic block-range event indexing via `GetBlockTransactionEvents`,
//!   decoding binary `ContractEvent` logs into v1/v2 events and reconciling
//!   100% of replayed state against on-chain views at the same finalized block
//! - `locate`: resolve any transaction hash to its block height, fee, status, and decoded events

mod codec;

use anyhow::{bail, Context, Result};
use codec::{decode_event, DecodedEvent, MandateV1, MandateV2, MandateView, ProtocolVersion, ReplayedState, TotalsV2};
use concordium_contracts_common::{from_bytes, schema::VersionedModuleSchema, to_bytes, Amount};
use concordium_rust_sdk::{
    types::{
        hashes::{BlockHash, TransactionHash},
        smart_contracts::{
            ContractContext, ContractTraceElement, InstanceInfo, InvokeContractResult,
            OwnedParameter, OwnedReceiveName,
        },
        AbsoluteBlockHeight, AccountTransactionEffects, BlockItemSummary, ContractAddress,
        RejectReason, TransactionStatus,
    },
    v2::{upward::Upward, BlockIdentifier, Client, Endpoint},
};
use futures::{stream, StreamExt, TryStreamExt};
use serde::Serialize;
use std::{env, str::FromStr, time::Duration};
use tonic::transport::ClientTlsConfig;

const DEFAULT_ENDPOINT: &str = "https://grpc.testnet.concordium.com:20000";
const DEFAULT_CONTRACT: &str = "13269";
const MAX_MANDATES: u64 = 256;

fn protocol_from_flag(flag: Option<&str>) -> Result<ProtocolVersion> {
    match flag {
        Some("v2") | None => Ok(ProtocolVersion::V2),
        Some("v1") => Ok(ProtocolVersion::V1),
        Some(other) => bail!("unsupported protocol version {other:?}; use v1 or v2"),
    }
}

#[derive(Serialize)]
struct SnapshotOutput {
    version: ProtocolVersion,
    contract: ContractRef,
    module: String,
    owner: String,
    block: String,
    balance: String,
    mandates: Vec<MandateView>,
    #[serde(skip_serializing_if = "Option::is_none")]
    totals: Option<TotalsView>,
}

#[derive(Serialize)]
struct ContractRef {
    index: u64,
    subindex: u64,
}

#[derive(Serialize)]
struct TotalsView {
    owner: String,
    default_evaluator: String,
    network_id: u64,
    mandate_count: u64,
    total_funded: String,
    total_settled: String,
    total_refunded: String,
    balance: String,
}

#[derive(Serialize)]
struct IndexedTransaction {
    block_height: u64,
    block_hash: String,
    hash: String,
    sender: String,
    ok: bool,
    cost_micro_ccd: String,
    energy: u64,
    kind: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    reject_code: Option<i32>,
    events: Vec<DecodedEvent>,
}

#[derive(Serialize)]
struct ReplayOutput {
    version: ProtocolVersion,
    contract: ContractRef,
    from_height: u64,
    to_height: u64,
    reconciled_block: String,
    reconciled: bool,
    mismatches: Vec<String>,
    total_funded: String,
    total_settled: String,
    total_refunded: String,
    derived_balance: String,
    onchain_balance: String,
    agents: Vec<String>,
    receipts: Vec<String>,
    mandates: Vec<MandateView>,
    transactions: Vec<IndexedTransaction>,
}

#[derive(Serialize)]
struct TransferView {
    from: ContractRef,
    to: String,
    amount_micro_ccd: String,
}

#[derive(Serialize)]
struct LocateOutput {
    hash: String,
    status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    block_hash: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    block_height: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    block_time: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    sender: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    contract: Option<ContractRef>,
    #[serde(skip_serializing_if = "Option::is_none")]
    entrypoint: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    amount_micro_ccd: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    parameter_hex: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    effect: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    module_ref: Option<String>,
    ok: bool,
    cost_micro_ccd: String,
    energy: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    reject_code: Option<i32>,
    transfers: Vec<TransferView>,
    events: Vec<DecodedEvent>,
}

async fn connect(url: &str) -> Result<Client> {
    let mut endpoint = Endpoint::from_str(url).context("invalid gRPC endpoint")?;
    if url.starts_with("https://") {
        endpoint = endpoint.tls_config(ClientTlsConfig::new().with_native_roots())?;
    }
    Client::new(endpoint).await.context("gRPC connect failed")
}

fn detect_version(info: &InstanceInfo) -> Result<(ProtocolVersion, String, String, u64)> {
    match info {
        InstanceInfo::V1 {
            owner,
            amount,
            methods,
            source_module,
            ..
        } => {
            let has_totals = methods
                .iter()
                .any(|m| m.as_receive_name().get_chain_name() == "mandate.getTotals");
            let version = if has_totals {
                ProtocolVersion::V2
            } else {
                ProtocolVersion::V1
            };
            Ok((
                version,
                source_module.to_string(),
                owner.to_string(),
                amount.micro_ccd(),
            ))
        }
        InstanceInfo::V0 { .. } => bail!("v0 contracts are not supported"),
    }
}

async fn read_snapshot_at(
    client: &mut Client,
    contract: ContractAddress,
    block: BlockHash,
) -> Result<SnapshotOutput> {
    let info = client
        .get_instance_info(contract, block)
        .await
        .context("get_instance_info failed")?
        .response;
    let (version, module, owner, balance) = detect_version(&info)?;

    // On v2, read `getTotals` first so we know exact `mandate_count` (never truncating at 256).
    let totals = if version == ProtocolVersion::V2 {
        let ctx = ContractContext {
            invoker: None,
            contract,
            amount: Amount::zero(),
            method: OwnedReceiveName::new_unchecked("mandate.getTotals".into()),
            parameter: OwnedParameter::empty(),
            energy: Some(concordium_rust_sdk::types::Energy::from(10_000)),
        };
        match client.invoke_instance(block, &ctx).await?.response {
            InvokeContractResult::Success {
                return_value: Some(rv),
                ..
            } => {
                let t: TotalsV2 = from_bytes(&rv.value)
                    .map_err(|_| anyhow::anyhow!("decode TotalsV2 failed"))?;
                Some(TotalsView {
                    owner: t.owner.to_string(),
                    default_evaluator: t.default_evaluator.to_string(),
                    network_id: t.network_id,
                    mandate_count: t.mandate_count,
                    total_funded: t.total_funded.to_string(),
                    total_settled: t.total_settled.to_string(),
                    total_refunded: t.total_refunded.to_string(),
                    balance: t.balance.to_string(),
                })
            }
            _ => None,
        }
    } else {
        None
    };

    let upper_id = totals
        .as_ref()
        .map(|t| t.mandate_count)
        .unwrap_or(MAX_MANDATES);
    let mut mandates = Vec::new();
    for id in 1..=upper_id {
        let param = OwnedParameter::try_from(to_bytes(&id))?;
        let ctx = ContractContext {
            invoker: None,
            contract,
            amount: Amount::zero(),
            method: OwnedReceiveName::new_unchecked("mandate.getMandate".into()),
            parameter: param,
            energy: Some(concordium_rust_sdk::types::Energy::from(10_000)),
        };
        let res = client
            .invoke_instance(block, &ctx)
            .await
            .context("invoke getMandate failed")?
            .response;
        match res {
            InvokeContractResult::Success {
                return_value: Some(rv),
                ..
            } => {
                let view = match version {
                    ProtocolVersion::V1 => {
                        let m: MandateV1 = from_bytes(&rv.value)
                            .map_err(|_| anyhow::anyhow!("decode MandateV1 failed"))?;
                        m.into_view(id)
                    }
                    ProtocolVersion::V2 => {
                        let m: MandateV2 = from_bytes(&rv.value)
                            .map_err(|_| anyhow::anyhow!("decode MandateV2 failed"))?;
                        m.into_view(id)
                    }
                };
                mandates.push(view);
            }
            InvokeContractResult::Failure { .. } => break,
            InvokeContractResult::Success {
                return_value: None, ..
            } => bail!("getMandate returned empty bytes"),
        }
    }

    Ok(SnapshotOutput {
        version,
        contract: ContractRef {
            index: contract.index,
            subindex: contract.subindex,
        },
        module,
        owner,
        block: block.to_string(),
        balance: balance.to_string(),
        mandates,
        totals,
    })
}

fn extract_for_contract(
    summary: &BlockItemSummary,
    contract: ContractAddress,
    version: ProtocolVersion,
    block_height: u64,
    block_hash: BlockHash,
) -> Result<Option<IndexedTransaction>> {
    let Some(at) = summary.details.as_known().and_then(|d| d.as_account_transaction()) else {
        return Ok(None);
    };
    let Some(effects) = at.effects.as_known() else {
        return Ok(None);
    };

    match effects {
        AccountTransactionEffects::ContractInitialized { data } if data.address == contract => {
            Ok(Some(IndexedTransaction {
                block_height,
                block_hash: block_hash.to_string(),
                hash: summary.hash.to_string(),
                sender: at.sender.to_string(),
                ok: true,
                cost_micro_ccd: at.cost.micro_ccd().to_string(),
                energy: summary.energy_cost.energy,
                kind: "init".to_string(),
                reject_code: None,
                events: Vec::new(),
            }))
        }
        AccountTransactionEffects::ContractUpdateIssued { effects } => {
            let mut matched = false;
            let mut kind = String::from("update");
            let mut decoded_events = Vec::new();
            for item in effects {
                if let Upward::Known(ContractTraceElement::Updated { data }) = item {
                    if data.address == contract {
                        matched = true;
                        let rn = data.receive_name.as_receive_name().get_chain_name();
                        kind = rn.strip_prefix("mandate.").unwrap_or(rn).to_string();
                        for raw in &data.events {
                            decoded_events.push(decode_event(version, raw.as_ref())?);
                        }
                    }
                }
            }
            if !matched {
                return Ok(None);
            }
            Ok(Some(IndexedTransaction {
                block_height,
                block_hash: block_hash.to_string(),
                hash: summary.hash.to_string(),
                sender: at.sender.to_string(),
                ok: true,
                cost_micro_ccd: at.cost.micro_ccd().to_string(),
                energy: summary.energy_cost.energy,
                kind,
                reject_code: None,
                events: decoded_events,
            }))
        }
        AccountTransactionEffects::None { reject_reason, .. } => {
            if let Upward::Known(RejectReason::RejectedReceive {
                reject_reason: code,
                contract_address,
                receive_name,
                ..
            }) = reject_reason
            {
                if *contract_address == contract {
                    let rn = receive_name.as_receive_name().get_chain_name();
                    let kind = rn.strip_prefix("mandate.").unwrap_or(rn).to_string();
                    return Ok(Some(IndexedTransaction {
                        block_height,
                        block_hash: block_hash.to_string(),
                        hash: summary.hash.to_string(),
                        sender: at.sender.to_string(),
                        ok: false,
                        cost_micro_ccd: at.cost.micro_ccd().to_string(),
                        energy: summary.energy_cost.energy,
                        kind,
                        reject_code: Some(*code),
                        events: Vec::new(),
                    }));
                }
            }
            Ok(None)
        }
        _ => Ok(None),
    }
}

async fn fetch_block_txs(
    client: &mut Client,
    contract: ContractAddress,
    version: ProtocolVersion,
    height: u64,
) -> Result<Vec<IndexedTransaction>> {
    let bi = BlockIdentifier::AbsoluteHeight(AbsoluteBlockHeight::from(height));
    let mut attempt = 0u32;
    loop {
        let step: Result<Vec<IndexedTransaction>> = async {
            let resp = client.get_block_transaction_events(bi).await?;
            let block_hash = resp.block_hash;
            let mut ev_stream = resp.response;
            let mut found = Vec::new();
            while let Some(summary) = ev_stream.try_next().await? {
                if let Some(tx) =
                    extract_for_contract(&summary, contract, version, height, block_hash)?
                {
                    found.push(tx);
                }
            }
            Ok(found)
        }
        .await;

        match step {
            Ok(found) => return Ok(found),
            Err(_) if attempt < 6 => {
                attempt += 1;
                tokio::time::sleep(Duration::from_millis(500 * (1u64 << attempt.min(4)))).await;
            }
            Err(err) => return Err(err),
        }
    }
}

async fn cmd_replay(
    client: &mut Client,
    contract: ContractAddress,
    from_height: u64,
    to_height: u64,
    concurrency: usize,
) -> Result<ReplayOutput> {
    if to_height < from_height {
        bail!("--to-height must be >= --from-height");
    }
    let end_bi = BlockIdentifier::AbsoluteHeight(AbsoluteBlockHeight::from(to_height));
    let end_block = client
        .get_block_info(end_bi)
        .await
        .context("get_block_info(to_height) failed")?
        .block_hash;

    let snapshot = read_snapshot_at(client, contract, end_block).await?;
    let version = snapshot.version;
    let mut state = ReplayedState::new(version);
    let mut per_height: Vec<(u64, Vec<IndexedTransaction>)> = stream::iter(from_height..=to_height)
        .map(|height| {
            let mut c = client.clone();
            async move {
                let found = fetch_block_txs(&mut c, contract, version, height).await?;
                Ok::<_, anyhow::Error>((height, found))
            }
        })
        .buffer_unordered(concurrency.max(1))
        .try_collect()
        .await?;

    per_height.sort_by_key(|(h, _)| *h);
    let mut transactions = Vec::new();
    for (_, txs) in per_height {
        for tx in txs {
            for ev in &tx.events {
                state.apply(ev)?;
            }
            transactions.push(tx);
        }
    }

    let mut mismatches = Vec::new();
    let derived_balance = state.derived_balance().to_string();
    if derived_balance != snapshot.balance {
        mismatches.push(format!(
            "balance mismatch: replayed={derived_balance}, onchain={}",
            snapshot.balance
        ));
    }
    if let Some(totals) = &snapshot.totals {
        if state.total_funded.to_string() != totals.total_funded {
            mismatches.push(format!(
                "total_funded mismatch: replayed={}, onchain={}",
                state.total_funded, totals.total_funded
            ));
        }
        if state.total_settled.to_string() != totals.total_settled {
            mismatches.push(format!(
                "total_settled mismatch: replayed={}, onchain={}",
                state.total_settled, totals.total_settled
            ));
        }
        if state.total_refunded.to_string() != totals.total_refunded {
            mismatches.push(format!(
                "total_refunded mismatch: replayed={}, onchain={}",
                state.total_refunded, totals.total_refunded
            ));
        }
        if state.mandates.len() as u64 != totals.mandate_count {
            mismatches.push(format!(
                "mandate_count mismatch: replayed={}, onchain={}",
                state.mandates.len(),
                totals.mandate_count
            ));
        }
    }
    let replayed_mandates: Vec<MandateView> = state.mandates.values().cloned().collect();
    if replayed_mandates != snapshot.mandates {
        mismatches.push(format!(
            "mandates mismatch: replayed {} mandates vs onchain {}",
            replayed_mandates.len(),
            snapshot.mandates.len()
        ));
        for (a, b) in replayed_mandates.iter().zip(snapshot.mandates.iter()) {
            if a != b {
                mismatches.push(format!("mandate {} differs: replayed={a:?} onchain={b:?}", a.id));
            }
        }
    }

    Ok(ReplayOutput {
        version,
        contract: ContractRef {
            index: contract.index,
            subindex: contract.subindex,
        },
        from_height,
        to_height,
        reconciled_block: end_block.to_string(),
        reconciled: mismatches.is_empty(),
        mismatches,
        total_funded: state.total_funded.to_string(),
        total_settled: state.total_settled.to_string(),
        total_refunded: state.total_refunded.to_string(),
        derived_balance,
        onchain_balance: snapshot.balance,
        agents: state.agents.into_iter().collect(),
        receipts: state.receipts.into_iter().collect(),
        mandates: replayed_mandates,
        transactions,
    })
}

async fn cmd_locate(
    client: &mut Client,
    tx_hex: &str,
    version: ProtocolVersion,
) -> Result<LocateOutput> {
    let hash = TransactionHash::from_str(tx_hex).context("invalid transaction hash")?;
    let status = client.get_block_item_status(&hash).await?;
    let (block_hash, summary) = match status {
        TransactionStatus::Finalized(outcomes) => {
            let (&bh, sum) = outcomes
                .iter()
                .next()
                .ok_or_else(|| anyhow::anyhow!("empty finalized map"))?;
            (bh, sum.clone())
        }
        TransactionStatus::Committed(_) => {
            return Ok(LocateOutput {
                hash: hash.to_string(),
                status: "committed".to_string(),
                block_hash: None,
                block_height: None,
                block_time: None,
                sender: None,
                contract: None,
                entrypoint: None,
                amount_micro_ccd: None,
                parameter_hex: None,
                effect: None,
                module_ref: None,
                ok: false,
                cost_micro_ccd: "0".to_string(),
                energy: 0,
                reject_code: None,
                transfers: Vec::new(),
                events: Vec::new(),
            });
        }
        TransactionStatus::Received => {
            return Ok(LocateOutput {
                hash: hash.to_string(),
                status: "received".to_string(),
                block_hash: None,
                block_height: None,
                block_time: None,
                sender: None,
                contract: None,
                entrypoint: None,
                amount_micro_ccd: None,
                parameter_hex: None,
                effect: None,
                module_ref: None,
                ok: false,
                cost_micro_ccd: "0".to_string(),
                energy: 0,
                reject_code: None,
                transfers: Vec::new(),
                events: Vec::new(),
            });
        }
    };
    let info = client.get_block_info(block_hash).await?.response;
    let block_time = info.block_slot_time.to_rfc3339();
    let at = summary
        .details
        .as_known()
        .and_then(|d| d.as_account_transaction())
        .ok_or_else(|| anyhow::anyhow!("not an account transaction"))?;

    let mut events = Vec::new();
    let mut transfers = Vec::new();
    let mut reject_code = None;
    let mut ok = true;
    let mut contract = None;
    let mut entrypoint = None;
    let mut amount_micro_ccd = None;
    let mut parameter_hex = None;
    let mut effect = None;
    let mut module_ref = None;

    if let Some(effects) = at.effects.as_known() {
        match effects {
            AccountTransactionEffects::ModuleDeployed { module_ref: deployed } => {
                effect = Some("module_deployed".to_string());
                module_ref = Some(deployed.to_string());
            }
            AccountTransactionEffects::ContractInitialized { data } => {
                effect = Some("contract_initialized".to_string());
                module_ref = Some(data.origin_ref.to_string());
                contract = Some(ContractRef {
                    index: data.address.index,
                    subindex: data.address.subindex,
                });
                entrypoint = Some("init".to_string());
                amount_micro_ccd = Some(data.amount.micro_ccd().to_string());
                if let Some(parameter) = &data.parameter {
                    parameter_hex = Some(hex::encode(parameter.as_ref()));
                }
                for raw in &data.events {
                    if let Ok(ev) = decode_event(version, raw.as_ref()) {
                        events.push(ev);
                    }
                }
            }
            AccountTransactionEffects::ContractUpdateIssued { effects } => {
                effect = Some("contract_update".to_string());
                for item in effects {
                    match item {
                        Upward::Known(ContractTraceElement::Updated { data }) => {
                            if contract.is_none() {
                                contract = Some(ContractRef {
                                    index: data.address.index,
                                    subindex: data.address.subindex,
                                });
                                let rn = data.receive_name.as_receive_name().get_chain_name();
                                entrypoint = Some(
                                    rn.strip_prefix("mandate.").unwrap_or(rn).to_string(),
                                );
                                amount_micro_ccd = Some(data.amount.micro_ccd().to_string());
                                parameter_hex = Some(hex::encode(data.message.as_ref()));
                            }
                            for raw in &data.events {
                                if let Ok(ev) = decode_event(version, raw.as_ref()) {
                                    events.push(ev);
                                }
                            }
                        }
                        Upward::Known(ContractTraceElement::Transferred { from, amount, to }) => {
                            transfers.push(TransferView {
                                from: ContractRef {
                                    index: from.index,
                                    subindex: from.subindex,
                                },
                                to: to.to_string(),
                                amount_micro_ccd: amount.micro_ccd().to_string(),
                            });
                        }
                        _ => {}
                    }
                }
            }
            AccountTransactionEffects::None { reject_reason, .. } => {
                effect = Some("rejected".to_string());
                ok = false;
                if let Upward::Known(RejectReason::RejectedReceive {
                    reject_reason: code,
                    contract_address,
                    receive_name,
                    parameter,
                }) = reject_reason
                {
                    reject_code = Some(*code);
                    contract = Some(ContractRef {
                        index: contract_address.index,
                        subindex: contract_address.subindex,
                    });
                    let rn = receive_name.as_receive_name().get_chain_name();
                    entrypoint = Some(rn.strip_prefix("mandate.").unwrap_or(rn).to_string());
                    parameter_hex = Some(hex::encode(parameter.as_ref()));
                }
            }
            _ => {}
        }
    }

    Ok(LocateOutput {
        hash: hash.to_string(),
        status: "finalized".to_string(),
        block_hash: Some(block_hash.to_string()),
        block_height: Some(info.block_height.height),
        block_time: Some(block_time),
        sender: Some(at.sender.to_string()),
        contract,
        entrypoint,
        amount_micro_ccd,
        parameter_hex,
        effect,
        module_ref,
        ok,
        cost_micro_ccd: at.cost.micro_ccd().to_string(),
        energy: summary.energy_cost.energy,
        reject_code,
        transfers,
        events,
    })
}

fn encode_parameter(args: &[String]) -> Result<()> {
    let schema_path = flag_value(args, "--schema").context("--schema is required")?;
    let contract_name = flag_value(args, "--contract-name").context("--contract-name is required")?;
    let parameter_file = flag_value(args, "--parameter-file").context("--parameter-file is required")?;
    let init = args.iter().any(|arg| arg == "--init");
    let bytes = std::fs::read(&schema_path).with_context(|| format!("read schema {schema_path}"))?;
    let schema: VersionedModuleSchema = from_bytes(&bytes).context("parse module schema")?;
    let json: serde_json::Value = serde_json::from_reader(
        std::fs::File::open(&parameter_file).with_context(|| format!("read parameter {parameter_file}"))?,
    )?;
    let ty = if init {
        schema
            .get_init_param_schema(&contract_name)
            .context("init parameter schema")?
    } else {
        let entrypoint = flag_value(args, "--entrypoint").context("--entrypoint is required")?;
        schema
            .get_receive_param_schema(&contract_name, &entrypoint)
            .context("receive parameter schema")?
    };
    let raw = ty.serial_value(&json).context("parameter does not match schema")?;
    println!(
        "{}",
        serde_json::json!({ "parameter_hex": hex::encode(raw) })
    );
    Ok(())
}

fn flag_value(args: &[String], name: &str) -> Option<String> {
    args.windows(2)
        .find(|w| w[0] == name)
        .map(|w| w[1].clone())
}

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<String> = env::args().skip(1).collect();
    let cmd = args.first().map(String::as_str).unwrap_or("help");
    if cmd == "encode" {
        return encode_parameter(&args);
    }
    let endpoint = flag_value(&args, "--endpoint").unwrap_or_else(|| DEFAULT_ENDPOINT.to_string());
    let index: u64 = flag_value(&args, "--contract")
        .unwrap_or_else(|| DEFAULT_CONTRACT.to_string())
        .parse()?;
    let subindex: u64 = flag_value(&args, "--subindex")
        .unwrap_or_else(|| "0".to_string())
        .parse()?;
    let contract = ContractAddress::new(index, subindex);

    match cmd {
        "snapshot" => {
            let mut client = connect(&endpoint).await?;
            let block = client.get_consensus_info().await?.last_finalized_block;
            let out = read_snapshot_at(&mut client, contract, block).await?;
            println!("{}", serde_json::to_string_pretty(&out)?);
        }
        "replay" => {
            let from_height: u64 = flag_value(&args, "--from-height")
                .context("--from-height is required")?
                .parse()?;
            let to_height: u64 = flag_value(&args, "--to-height")
                .context("--to-height is required")?
                .parse()?;
            let concurrency: usize = flag_value(&args, "--concurrency")
                .unwrap_or_else(|| "3".to_string())
                .parse()?;
            let mut client = connect(&endpoint).await?;
            let out = cmd_replay(&mut client, contract, from_height, to_height, concurrency).await?;
            println!("{}", serde_json::to_string_pretty(&out)?);
            if !out.reconciled {
                bail!("reconciliation failed");
            }
        }
        "locate" => {
            let tx = flag_value(&args, "--tx").context("--tx is required")?;
            let version = protocol_from_flag(flag_value(&args, "--version").as_deref())?;
            let mut client = connect(&endpoint).await?;
            let out = cmd_locate(&mut client, &tx, version).await?;
            println!("{}", serde_json::to_string_pretty(&out)?);
        }
        _ => {
            eprintln!(
                "Usage:\n  \
                 mandate-indexer snapshot [--contract 13269] [--subindex 0] [--endpoint URL]\n  \
                 mandate-indexer replay   --contract 13269 --from-height H1 --to-height H2 [--endpoint URL]\n  \
                 mandate-indexer locate   --tx HASH [--version v2] [--endpoint URL]\n  \
                 mandate-indexer encode   --schema SCHEMA --contract-name NAME (--entrypoint NAME | --init) --parameter-file FILE\n\
                 Defaults: contract 13269, protocol v2. A historical transaction needs --version v1."
            );
            std::process::exit(2);
        }
    }
    Ok(())
}

#[cfg(test)]
mod cli_tests {
    use super::{protocol_from_flag, DEFAULT_CONTRACT};
    use crate::codec::ProtocolVersion;

    #[test]
    fn default_contract_is_the_live_v2_instance() {
        assert_eq!(DEFAULT_CONTRACT, "13269");
    }

    #[test]
    fn locate_defaults_to_v2_and_rejects_an_unknown_version() {
        assert_eq!(protocol_from_flag(None).unwrap(), ProtocolVersion::V2);
        assert_eq!(protocol_from_flag(Some("v2")).unwrap(), ProtocolVersion::V2);
        assert_eq!(protocol_from_flag(Some("v1")).unwrap(), ProtocolVersion::V1);
        assert!(protocol_from_flag(Some("v3")).is_err());
    }
}
