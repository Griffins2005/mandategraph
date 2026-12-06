#!/usr/bin/env bash
# Stateful multi-account v2 MandateGraph deployment & live voucher proof pipeline
# (DRY-RUN BY DEFAULT — never submits transactions unless `--execute` is passed).
#
# Never touches the existing closed v1 contract (`mandategraph`, <13175,0>).
# Never runs on mainnet (hard-wired to testnet network_id=2).
# Requires FOUR distinct canonical Concordium testnet accounts (verified to have
# distinct 29-byte Concordium account identities):
#   - owner        (funds root, registers agents, revokes, closes & receives refund)
#   - orchestrator (root holder, delegates bounded child mandates)
#   - worker       (child holder, runs real repo-audit task & redeems signed voucher)
#   - evaluator    (independently verifies deliverable & signs 132-byte voucher)
#
# Live mutations (--execute) go through backend/app/blockchain/live_exec.py.
# That path claims the SQLite journal, encodes parameters with the module schema,
# and verifies finality before the next stage. A dry run only prints commands.
# Stateful stages (every downstream stage reads finalized upstream outputs via
# `mandate-indexer`, with zero hardcoded mandate IDs or block placeholders):
#   1. Build v2 Wasm (--verifiable optional) + embedded schema; record build provenance
#   2. Deploy module & init contract; capture real CONTRACT_INDEX, MODULE_REF, INIT_BLOCK_HEIGHT
#   3. Write authoritative DeploymentConfig manifest (.deploy-v2/deployment.json)
#   4. Register orchestrator and worker accounts
#   5. Fund 100 CCD root mandate; extract finalized ROOT_ID from Created event
#   6. Delegate 60 CCD child mandate; extract finalized CHILD_ID from Created event
#   7. Adversarial checks: reject 50 CCD overspend (-18) & evaluator substitution (-4)
#   8. Run real worker task (repo_audit_service) + independent evaluator verification,
#      build executable 132-byte SettlementVoucher from finalized v2 snapshot (ms deadline),
#      invoke --voucher-signer-cmd to obtain evaluator AccountSignatures, submit
#      settleWithVoucher from worker, verify transfer, and reject duplicate replay (-25)
#   9. Two-phase revocation: revoke ROOT_ID & assert premature close fails (-28) inside grace
#  10. Wait for claim_grace_ms, close CHILD_ID & ROOT_ID, capture real CLOSE_BLOCK_HEIGHT
#  11. Independently reconcile full execution via verify_v2.sh (mandate-indexer replay)
#
# Usage (safe dry-run):
#   ./deploy_v2.sh --owner OWNER --orchestrator ORCH --worker WORK --evaluator EVAL
set -euo pipefail

EXECUTE=0
VERIFIABLE=0
OWNER=""
ORCHESTRATOR=""
WORKER=""
EVALUATOR=""
MODULE_NAME="mandategraph_v2"
CONTRACT_NAME="mandategraph_v2"
GRACE_MS="15000"
VOUCHER_SIGNER_CMD=""
ALLOW_DIRECT_SETTLE=0
ENDPOINT="grpc.testnet.concordium.com"
PORT="20000"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --execute) EXECUTE=1; shift ;;
    --verifiable) VERIFIABLE=1; shift ;;
    --owner) OWNER="$2"; shift 2 ;;
    --orchestrator) ORCHESTRATOR="$2"; shift 2 ;;
    --worker) WORKER="$2"; shift 2 ;;
    --evaluator) EVALUATOR="$2"; shift 2 ;;
    --module-name) MODULE_NAME="$2"; shift 2 ;;
    --contract-name) CONTRACT_NAME="$2"; shift 2 ;;
    --claim-grace-ms) GRACE_MS="$2"; shift 2 ;;
    --voucher-signer-cmd) VOUCHER_SIGNER_CMD="$2"; shift 2 ;;
    --allow-direct-settle-without-voucher) ALLOW_DIRECT_SETTLE=1; shift ;;
    --grpc-ip) ENDPOINT="$2"; shift 2 ;;
    --grpc-port) PORT="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,32p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "$OWNER" || -z "$ORCHESTRATOR" || -z "$WORKER" || -z "$EVALUATOR" ]]; then
  echo "Error: --owner, --orchestrator, --worker, and --evaluator are all required." >&2
  exit 2
fi

if [[ "$CONTRACT_NAME" == "mandategraph" || "$MODULE_NAME" == "mandategraph" ]]; then
  echo "Refusing to overwrite legacy v1 name 'mandategraph'. Use 'mandategraph_v2' or another v2 name." >&2
  exit 2
fi

if [[ "$ENDPOINT" == *"mainnet"* ]]; then
  echo "Refusing to target mainnet endpoint '$ENDPOINT'." >&2
  exit 2
fi

UNIQUE_COUNT="$(printf '%s\n' "$OWNER" "$ORCHESTRATOR" "$WORKER" "$EVALUATOR" | sort -u | wc -l | tr -d ' ')"
if [[ "$UNIQUE_COUNT" -ne 4 ]]; then
  echo "Error: v2 deployment requires 4 distinct accounts (owner, orchestrator, worker, evaluator)." >&2
  exit 2
fi

if [[ "$EXECUTE" -eq 1 && -z "$VOUCHER_SIGNER_CMD" && "$ALLOW_DIRECT_SETTLE" -eq 0 ]]; then
  echo "Error: --execute requires --voucher-signer-cmd '<cmd>' (to sign the post-deployment 132-byte voucher) or explicit --allow-direct-settle-without-voucher." >&2
  exit 2
fi

ROOT="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$ROOT/../.." && pwd)"
WORK="$ROOT/.deploy-v2"
WASM="$WORK/mandate.wasm.v1"
SCHEMA="$WORK/schema.bin"
GRPC=(--grpc-ip "$ENDPOINT" --grpc-port "$PORT" --secure)
GRPC_URL="https://${ENDPOINT}:${PORT}"
PY="$REPO/backend/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY="python3"
fi
INDEXER="$REPO/indexer/target/release/mandate-indexer"
if [[ ! -x "$INDEXER" ]]; then
  INDEXER="$REPO/indexer/target/debug/mandate-indexer"
fi

mkdir -p "$WORK"

resolve_addr() {
  local name="$1"
  if [[ "$EXECUTE" -eq 0 ]]; then
    echo "$name"
    return
  fi
  local out
  out="$(concordium-client account show "$name" "${GRPC[@]}")"
  local addr
  addr="$(printf '%s\n' "$out" | sed -n 's/^Address:[[:space:]]*//p' | head -1)"
  if [[ -z "$addr" ]]; then
    echo "Error: could not resolve Concordium address for account '$name'." >&2
    exit 1
  fi
  echo "$addr"
}

OWNER_ADDR="$(resolve_addr "$OWNER")"
ORCH_ADDR="$(resolve_addr "$ORCHESTRATOR")"
WORK_ADDR="$(resolve_addr "$WORKER")"
EVAL_ADDR="$(resolve_addr "$EVALUATOR")"

# Enforce 4 distinct 29-byte canonical Concordium accounts.
UNIQUE_ADDRS="$(printf '%s\n' "$OWNER_ADDR" "$ORCH_ADDR" "$WORK_ADDR" "$EVAL_ADDR" | sort -u | wc -l | tr -d ' ')"
if [[ "$UNIQUE_ADDRS" -ne 4 ]]; then
  echo "Error: resolved account addresses must all be distinct." >&2
  exit 2
fi
if [[ "$EXECUTE" -eq 1 ]]; then
  if [[ ! -x "$INDEXER" ]]; then
    echo "Error: mandate-indexer binary not built. Run 'cargo build --release' in $REPO/indexer first." >&2
    exit 1
  fi
  PYTHONPATH="$REPO/backend" "$PY" - "$OWNER_ADDR" "$ORCH_ADDR" "$WORK_ADDR" "$EVAL_ADDR" <<'PYEOF'
import sys
from app.parameters import canonical_account_id
ids = [canonical_account_id(a) for a in sys.argv[1:]]
if any(x is None for x in ids):
    sys.exit("Error: one or more resolved Concordium addresses failed Base58Check validation.")
if len(set(ids)) != 4:
    sys.exit("Error: two or more role addresses are Concordium aliases of the SAME 29-byte account.")
PYEOF
fi

echo "==> [1/11] Building v2 Wasm module and embedded event schema (verifiable=$VERIFIABLE)"
if [[ "${MANDATEGRAPH_SKIP_BUILD:-0}" == "1" && -f "$WASM" && -f "$SCHEMA" ]]; then
  echo "    using existing wasm and schema"
else
  if [[ "$VERIFIABLE" -eq 1 ]]; then
    (cd "$ROOT" && cargo concordium build --verifiable --out "$WASM")
  else
    (cd "$ROOT" && cargo concordium build --out "$WASM")
  fi
  cargo concordium schema-base64 --module "$WASM" --out "$WORK/schema.b64"
  base64 -d -i "$WORK/schema.b64" >"$SCHEMA"
fi

WASM_SHA256="$(shasum -a 256 "$WASM" | awk '{print $1}')"
GIT_COMMIT="$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown)"
echo "    git=$GIT_COMMIT wasm_sha256=$WASM_SHA256"

if [[ -f "$WORK/create_root.result" ]]; then
  EXPIRES="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["events"][0]["expires"])' "$WORK/create_root.result")"
else
  EXPIRES="$("$PY" -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))')"
fi
VOUCHER_DEADLINE="$("$PY" -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.456Z"))')"

cat >"$WORK/init.json" <<EOF
{
  "evaluator": "$EVAL_ADDR",
  "network_id": 2
}
EOF
printf '"%s"\n' "$ORCH_ADDR" >"$WORK/register_orchestrator.json"
printf '"%s"\n' "$WORK_ADDR" >"$WORK/register_worker.json"

cat >"$WORK/root.json" <<EOF
{
  "holder": "$ORCH_ADDR",
  "scope": 3,
  "expires": "$EXPIRES",
  "delegable": true,
  "evaluator": { "None": [] },
  "claim_grace_ms": $GRACE_MS
}
EOF

run_cmd() {
  if [[ "$EXECUTE" -eq 0 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
    return 0
  fi
  "$@"
}

extract_tx_from_file() {
  PYTHONPATH="$REPO/backend" "$PY" - "$1" <<'PYEOF'
import sys
from pathlib import Path
from app.blockchain.finality import extract_tx_hash
h = extract_tx_hash(Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace"))
if not h:
    sys.exit("Error: failed to extract 64-hex transaction hash from CLI output")
print(h)
PYEOF
}

locate_field() {
  local tx_hash="$1"
  local expr="$2"
  "$INDEXER" locate --tx "$tx_hash" --version v2 --endpoint "$GRPC_URL" | "$PY" -c "import json,sys; d=json.load(sys.stdin); print($expr)"
}

json_field() {
  "$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1" "$2"
}

run_live() {
  local out="$1"
  local command="$2"
  shift 2
  local step="" sender="" sender_name=""
  local rest=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --step) step="$2"; shift 2 ;;
      --sender) sender="$2"; shift 2 ;;
      --sender-name) sender_name="$2"; shift 2 ;;
      *) rest+=("$1"); shift ;;
    esac
  done
  PYTHONPATH="$REPO/backend" "$PY" -m app.blockchain.live_exec \
    --journal "$WORK/journal.sqlite" \
    --run-id deploy-v2 \
    --step "$step" \
    --sender "$sender" \
    --sender-name "$sender_name" \
    --grpc-ip "$ENDPOINT" \
    --grpc-port "$PORT" \
    --out "$out" \
    "$command" \
    "${rest[@]}"
}

expect_reject() {
  local label="$1"
  local pattern="$2"
  local logfile="$3"
  shift 3
  if [[ "$EXECUTE" -eq 0 ]]; then
    printf '[dry-run expect-reject %s]' "$label"
    printf ' %q' "$@"
    printf '\n'
    return 0
  fi
  set +e
  "$@" | tee "$logfile"
  local status=$?
  set -e
  if [[ "$status" -eq 0 ]]; then
    echo "PROTOCOL FAILURE: expected rejection for $label, but transaction succeeded." >&2
    exit 1
  fi
  if ! grep -q -E "$pattern" "$logfile"; then
    echo "Unexpected rejection reason for $label (expected /$pattern/). See $logfile" >&2
    exit 1
  fi
}

echo "==> [2/11] Deploy module & init contract ($CONTRACT_NAME, execute=$EXECUTE)"
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client module deploy "$WASM" --name "$MODULE_NAME" --sender "$OWNER" --no-confirm "${GRPC[@]}"
  run_cmd concordium-client contract init "$MODULE_NAME" --contract mandate --parameter-json "$WORK/init.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --name "$CONTRACT_NAME" --no-confirm "${GRPC[@]}"
  CONTRACT_INDEX="DRYRUN_CONTRACT_INDEX"
  INIT_BLOCK_HEIGHT="DRYRUN_INIT_HEIGHT"
  ROOT_ID="DRYRUN_ROOT_ID"
  CHILD_ID="DRYRUN_CHILD_ID"
  CLOSE_BLOCK_HEIGHT="DRYRUN_CLOSE_HEIGHT"
else
  run_live "$WORK/module.json" module-deploy \
    --step deploy-module --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --wasm "$WASM" --module-name "$MODULE_NAME"
  MODULE_REF="$(json_field "$WORK/module.json" module_ref)"
  run_live "$WORK/init.json.result" contract-init \
    --step init-contract --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --module-ref "$MODULE_REF" --module-name "$MODULE_NAME" --contract-name "$CONTRACT_NAME" \
    --schema "$SCHEMA" --parameter-file "$WORK/init.json" --indexer "$INDEXER"
  CONTRACT_INDEX="$(json_field "$WORK/init.json.result" contract_index)"
  INIT_BLOCK_HEIGHT="$(json_field "$WORK/init.json.result" block_height)"
  INIT_BLOCK_HASH="$(json_field "$WORK/init.json.result" block_hash)"
  echo "    finalized contract=<$CONTRACT_INDEX,0> module=$MODULE_REF init_height=$INIT_BLOCK_HEIGHT"

  echo "==> [3/11] Write authoritative DeploymentConfig manifest ($WORK/deployment.json)"
  PYTHONPATH="$REPO/backend" "$PY" - "$WORK/deployment.json" "$CONTRACT_INDEX" "$CONTRACT_NAME" "$MODULE_REF" "$SCHEMA" "$INIT_BLOCK_HEIGHT" "$INIT_BLOCK_HASH" "$GRPC_URL" "$OWNER_ADDR" "$ORCH_ADDR" "$WORK_ADDR" "$EVAL_ADDR" <<'PYEOF'
import json, sys
from pathlib import Path
from app.deployment import DeploymentConfig
_, out_path, idx, name, mod, schema, bh, bhash, ep, own, orch, wrk, ev = sys.argv
cfg = DeploymentConfig(
    network="testnet",
    network_id=2,
    endpoint=ep,
    contract_index=int(idx),
    contract_subindex=0,
    contract_name=name,
    protocol_version="v2",
    module_ref=mod,
    schema_path=Path(schema),
    deployment_block_height=int(bh),
    deployment_block_hash=bhash,
    roles={"owner": own, "orchestrator": orch, "worker": wrk, "evaluator": ev},
)
Path(out_path).write_text(json.dumps(cfg.to_dict(), indent=2) + "\n", encoding="utf-8")
PYEOF
fi

echo "==> [4/11] Register orchestrator ($ORCH_ADDR) and worker ($WORK_ADDR)"
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint registerAgent --parameter-json "$WORK/register_orchestrator.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint registerAgent --parameter-json "$WORK/register_worker.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
else
  run_live "$WORK/register_orchestrator.result" contract-update \
    --step register-orchestrator --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --deployment "$WORK/deployment.json" --entrypoint registerAgent \
    --parameter-file "$WORK/register_orchestrator.json" --contract-name "$CONTRACT_NAME" --indexer "$INDEXER"
  run_live "$WORK/register_worker.result" contract-update \
    --step register-worker --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --deployment "$WORK/deployment.json" --entrypoint registerAgent \
    --parameter-file "$WORK/register_worker.json" --contract-name "$CONTRACT_NAME" --indexer "$INDEXER"
fi

echo "==> [5/11] Fund 100 CCD root mandate (claim_grace_ms=$GRACE_MS) and extract finalized ROOT_ID"
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint createRoot --parameter-json "$WORK/root.json" --schema "$SCHEMA" --amount 100 --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
else
  run_live "$WORK/create_root.result" contract-update \
    --step create-root --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --deployment "$WORK/deployment.json" --entrypoint createRoot \
    --parameter-file "$WORK/root.json" --amount-micro 100000000 \
    --contract-name "$CONTRACT_NAME" --indexer "$INDEXER" --expected-event-kind created
  ROOT_TX="$(json_field "$WORK/create_root.result" tx_hash)"
  ROOT_ID="$(json_field "$WORK/create_root.result" mandate_id)"
  echo "    finalized ROOT_ID=$ROOT_ID (tx=$ROOT_TX)"
fi

cat >"$WORK/child.json" <<EOF
{
  "parent": ${ROOT_ID/DRYRUN_ROOT_ID/1},
  "holder": "$WORK_ADDR",
  "scope": 1,
  "budget": 60000000,
  "expires": "$EXPIRES",
  "delegable": false,
  "evaluator": { "Some": ["$EVAL_ADDR"] },
  "claim_grace_ms": $GRACE_MS
}
EOF

echo "==> [6/11] Delegate 60 CCD child mandate from orchestrator to worker and extract finalized CHILD_ID"
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/child.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"
else
  run_live "$WORK/delegate.result" contract-update \
    --step delegate-child --sender "$ORCH_ADDR" --sender-name "$ORCHESTRATOR" \
    --deployment "$WORK/deployment.json" --entrypoint delegate \
    --parameter-file "$WORK/child.json" --contract-name "$CONTRACT_NAME" \
    --indexer "$INDEXER" --expected-event-kind created
  CHILD_TX="$(json_field "$WORK/delegate.result" tx_hash)"
  CHILD_ID="$(json_field "$WORK/delegate.result" mandate_id)"
  echo "    finalized CHILD_ID=$CHILD_ID (tx=$CHILD_TX)"
fi

cat >"$WORK/overspend.json" <<EOF
{
  "parent": ${ROOT_ID/DRYRUN_ROOT_ID/1},
  "holder": "$WORK_ADDR",
  "scope": 1,
  "budget": 50000000,
  "expires": "$EXPIRES",
  "delegable": false,
  "evaluator": { "None": [] },
  "claim_grace_ms": 0
}
EOF

cat >"$WORK/bad_evaluator.json" <<EOF
{
  "parent": ${ROOT_ID/DRYRUN_ROOT_ID/1},
  "holder": "$WORK_ADDR",
  "scope": 1,
  "budget": 1000000,
  "expires": "$EXPIRES",
  "delegable": false,
  "evaluator": { "Some": ["$ORCH_ADDR"] },
  "claim_grace_ms": 0
}
EOF

echo "==> [7/11] Adversarial checks: reject 50 CCD overspend (-18) & evaluator substitution (-4)"
if [[ "$EXECUTE" -eq 0 ]]; then
  expect_reject "50 CCD overspend" "BudgetExceeded|code -18" "$WORK/overspend.txt" \
    concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/overspend.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"
  expect_reject "evaluator substitution" "Unauthorized|code -4" "$WORK/bad_evaluator.txt" \
    concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/bad_evaluator.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"
else
  run_live "$WORK/overspend.result" contract-update \
    --step reject-overspend --sender "$ORCH_ADDR" --sender-name "$ORCHESTRATOR" \
    --deployment "$WORK/deployment.json" --entrypoint delegate \
    --parameter-file "$WORK/overspend.json" --contract-name "$CONTRACT_NAME" \
    --indexer "$INDEXER" --expect-ok false --expected-reject-code -18
  run_live "$WORK/bad_evaluator.result" contract-update \
    --step reject-evaluator --sender "$ORCH_ADDR" --sender-name "$ORCHESTRATOR" \
    --deployment "$WORK/deployment.json" --entrypoint delegate \
    --parameter-file "$WORK/bad_evaluator.json" --contract-name "$CONTRACT_NAME" \
    --indexer "$INDEXER" --expect-ok false --expected-reject-code -4
fi

echo "==> [8/11] Execute real repo-audit service, verify deliverable, build finalized 132-byte voucher, redeem & reject replay"
if [[ "$EXECUTE" -eq 0 ]]; then
  echo "[dry-run] worker executes repo_audit_service on contracts/mandate/src; evaluator independently verifies every SHA-256"
  echo "[dry-run] vouchers_from_snapshot() builds executable 132-byte SettlementVoucher (deadline=$VOUCHER_DEADLINE)"
  echo "[dry-run] external --voucher-signer-cmd produces AccountSignatures -> worker submits settleWithVoucher -> replay rejected (-25)"
else
  # Produce & independently verify real artifact; build executable voucher from finalized v2 snapshot!
  MANDATEGRAPH_COMMIT="$GIT_COMMIT" PYTHONPATH="$REPO/backend" "$PY" - "$REPO" "$WORK" "$CONTRACT_INDEX" "$CHILD_ID" "$VOUCHER_DEADLINE" "$GRPC_URL" "$INDEXER" <<'PYEOF'
import json, os, sys
from pathlib import Path
from app.agents.repo_audit_service import AuditTask, evaluate_deliverable, execute_worker_task
from app.blockchain.indexer import fetch_snapshot
from app.blockchain.transactions import vouchers_from_snapshot
from app.chain import Snapshot

_, repo_s, work_s, idx_s, cid_s, deadline, ep, idx_bin = sys.argv
repo, work = Path(repo_s), Path(work_s)
task = AuditTask(
    task_id="mandate-src-audit",
    target_dir=repo / "contracts" / "mandate" / "src",
    commit=os.environ["MANDATEGRAPH_COMMIT"],
)
deliv = execute_worker_task(task, mandate_id=int(cid_s))
ok, reason = evaluate_deliverable(
    task,
    mandate_id=int(cid_s),
    canonical_json=deliv.canonical_json,
    claimed_evidence_hex=deliv.evidence_hex,
    claimed_receipt_hex=deliv.receipt_hex,
)
if not ok:
    sys.exit(f"Evaluator rejected deliverable: {reason}")
(work / "deliverable.json").write_text(deliv.canonical_json + "\n", encoding="utf-8")

raw = fetch_snapshot(contract_index=int(idx_s), subindex=0, endpoint=ep, binary=Path(idx_bin))
snap = Snapshot(
    balance=raw["balance"],
    mandates=raw["mandates"],
    block=raw["block"],
    version=raw["version"],
    source=raw["source"],
    contract_index=int(idx_s),
    contract_subindex=0,
    module=raw.get("module", ""),
    totals=raw.get("totals"),
)
vouchers = vouchers_from_snapshot(
    snap,
    [{
        "mandate_id": int(cid_s),
        "operation": 1,
        "cost": 25_000_000,
        "receipt_hex": deliv.receipt_hex,
        "evidence_hex": deliv.evidence_hex,
    }],
    deadline,
)
req = vouchers[0]
(work / "voucher_request.json").write_text(json.dumps(req, indent=2) + "\n", encoding="utf-8")
(work / "voucher_signing_bytes.bin").write_bytes(bytes.fromhex(req["signing_bytes_hex"]))
(work / "settle_direct.json").write_text(json.dumps({
    "id": int(cid_s),
    "operation": 1,
    "cost": 25_000_000,
    "receipt": list(bytes.fromhex(deliv.receipt_hex)),
    "evidence": list(bytes.fromhex(deliv.evidence_hex)),
}, indent=2) + "\n", encoding="utf-8")
print(f"    verified deliverable ({reason}); built 132-byte voucher at block {snap.block[:16]}...")
PYEOF

  if [[ -n "$VOUCHER_SIGNER_CMD" ]]; then
    eval "$VOUCHER_SIGNER_CMD" "$WORK/voucher_request.json" "$WORK/voucher_signatures.json"
    PYTHONPATH="$REPO/backend" "$PY" - "$WORK/voucher_request.json" "$WORK/voucher_signatures.json" "$WORK/settle_voucher.json" <<'PYEOF'
import json, sys
from pathlib import Path
from app.blockchain.vouchers import format_voucher_update_param
req = json.loads(Path(sys.argv[1]).read_text())
sigs = json.loads(Path(sys.argv[2]).read_text())
param = format_voucher_update_param(req, sigs)
Path(sys.argv[3]).write_text(json.dumps(param, indent=2) + "\n", encoding="utf-8")
PYEOF
    run_live "$WORK/settle_voucher.result" contract-update \
      --step settle-voucher --sender "$WORK_ADDR" --sender-name "$WORKER" \
      --deployment "$WORK/deployment.json" --entrypoint settleWithVoucher \
      --parameter-file "$WORK/settle_voucher.json" --contract-name "$CONTRACT_NAME" \
      --indexer "$INDEXER" --expected-event-kind settled
    run_live "$WORK/voucher_replay.result" contract-update \
      --step settle-voucher-replay --sender "$WORK_ADDR" --sender-name "$WORKER" \
      --deployment "$WORK/deployment.json" --entrypoint settleWithVoucher \
      --parameter-file "$WORK/settle_voucher.json" --contract-name "$CONTRACT_NAME" \
      --indexer "$INDEXER" --expect-ok false --expected-reject-code -25
  else
    echo "Warning: direct evaluator settlement is not the voucher proof." >&2
    run_live "$WORK/settle_direct.result" contract-update \
      --step settle-direct --sender "$EVAL_ADDR" --sender-name "$EVALUATOR" \
      --deployment "$WORK/deployment.json" --entrypoint settle \
      --parameter-file "$WORK/settle_direct.json" --contract-name "$CONTRACT_NAME" \
      --indexer "$INDEXER" --expected-event-kind settled
  fi
fi

printf '%s\n' "${ROOT_ID/DRYRUN_ROOT_ID/1}" >"$WORK/id_root.json"
printf '%s\n' "${CHILD_ID/DRYRUN_CHILD_ID/2}" >"$WORK/id_child.json"

echo "==> [9/11] Two-phase revocation: revoke ROOT_ID & assert premature close is blocked inside claim_grace_ms"
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint revoke --parameter-json "$WORK/id_root.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
else
  run_live "$WORK/revoke.result" contract-update \
    --step revoke-root --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --deployment "$WORK/deployment.json" --entrypoint revoke \
    --parameter-file "$WORK/id_root.json" --contract-name "$CONTRACT_NAME" --indexer "$INDEXER"
fi
if [[ "$GRACE_MS" -gt 0 ]]; then
  if [[ "$EXECUTE" -eq 0 ]]; then
    expect_reject "premature close inside grace window" "NotClosable|code -28" "$WORK/premature_close.txt" \
      concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_child.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
  else
    run_live "$WORK/premature_close.result" contract-update \
      --step premature-close --sender "$OWNER_ADDR" --sender-name "$OWNER" \
      --deployment "$WORK/deployment.json" --entrypoint close \
      --parameter-file "$WORK/id_child.json" --contract-name "$CONTRACT_NAME" \
      --indexer "$INDEXER" --expect-ok false --expected-reject-code -28
  fi
fi

echo "==> [10/11] Wait for claim_grace_ms, close CHILD_ID & ROOT_ID and refund 75 CCD to owner"
if [[ "$EXECUTE" -eq 1 && "$GRACE_MS" -gt 0 ]]; then
  WAIT_SECS=$(( (GRACE_MS + 1999) / 1000 ))
  echo "Sleeping ${WAIT_SECS}s for claim_grace_ms to elapse..."
  sleep "$WAIT_SECS"
fi
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_child.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_root.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
else
  run_live "$WORK/close_child.result" contract-update \
    --step close-child --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --deployment "$WORK/deployment.json" --entrypoint close \
    --parameter-file "$WORK/id_child.json" --contract-name "$CONTRACT_NAME" --indexer "$INDEXER"
  run_live "$WORK/close_root.result" contract-update \
    --step close-root --sender "$OWNER_ADDR" --sender-name "$OWNER" \
    --deployment "$WORK/deployment.json" --entrypoint close \
    --parameter-file "$WORK/id_root.json" --contract-name "$CONTRACT_NAME" --indexer "$INDEXER"
  CLOSE_TX="$(json_field "$WORK/close_root.result" tx_hash)"
  CLOSE_BLOCK_HEIGHT="$(json_field "$WORK/close_root.result" block_height)"
fi

echo "==> [11/11] Reconcile full execution via raw gRPC v2 event indexer (no placeholders)"
run_cmd "$ROOT/verify_v2.sh" "$CONTRACT_INDEX" "$INIT_BLOCK_HEIGHT" "$CLOSE_BLOCK_HEIGHT"
