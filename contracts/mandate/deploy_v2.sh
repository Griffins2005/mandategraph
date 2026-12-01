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
# Stateful stages (every downstream stage reads finalized upstream outputs via
# `mandate-indexer`, with zero hardcoded mandate IDs or block placeholders):
#   1. Build v2 Wasm (--verifiable optional) + embedded schema; record build provenance
#   2. Deploy module & init contract; capture real CONTRACT_INDEX, MODULE_REF, INIT_BLOCK_HEIGHT
#   3. Write authoritative DeploymentConfig manifest (.deploy-v2/deployment.json)
#   4. Register orchestrator and worker accounts
#   5. Fund 100 CCD root mandate; extract finalized ROOT_ID from Created event
#   6. Delegate 60 CCD child mandate; extract finalized CHILD_ID from Created event
#   7. Adversarial checks: reject 50 CCD overspend (-15) & evaluator substitution (-12)
#   8. Run real worker task (repo_audit_service) + independent evaluator verification,
#      build executable 132-byte SettlementVoucher from finalized v2 snapshot (ms deadline),
#      invoke --voucher-signer-cmd to obtain evaluator AccountSignatures, submit
#      settleWithVoucher from worker, verify transfer, and reject duplicate replay (-21)
#   9. Two-phase revocation: revoke ROOT_ID & assert premature close fails (-23) inside grace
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
if [[ "$VERIFIABLE" -eq 1 ]]; then
  (cd "$ROOT" && cargo concordium build --verifiable --out "$WASM")
else
  (cd "$ROOT" && cargo concordium build --out "$WASM")
fi
cargo concordium schema-base64 --module "$WASM" --out "$WORK/schema.b64"
base64 -d -i "$WORK/schema.b64" >"$SCHEMA"

WASM_SHA256="$(shasum -a 256 "$WASM" | awk '{print $1}')"
GIT_COMMIT="$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown)"
echo "    git=$GIT_COMMIT wasm_sha256=$WASM_SHA256"

EXPIRES="$("$PY" -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))')"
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
  "evaluator": null,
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
  concordium-client module deploy "$WASM" --name "$MODULE_NAME" --sender "$OWNER" --no-confirm "${GRPC[@]}" | tee "$WORK/deploy.txt"
  MODULE_REF="$(sed -n "s/.*'\([0-9a-fA-F]\{64\}\)'.*/\1/p" "$WORK/deploy.txt" | head -1)"
  concordium-client contract init "$MODULE_NAME" --contract mandate --parameter-json "$WORK/init.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --name "$CONTRACT_NAME" --no-confirm "${GRPC[@]}" | tee "$WORK/init.txt"
  INIT_TX="$(extract_tx_from_file "$WORK/init.txt")"
  "$INDEXER" locate --tx "$INIT_TX" --version v2 --endpoint "$GRPC_URL" >"$WORK/init_locate.json"
  CONTRACT_INDEX="$("$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["contract"]["index"])' "$WORK/init_locate.json")"
  INIT_BLOCK_HEIGHT="$("$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["block_height"])' "$WORK/init_locate.json")"
  INIT_BLOCK_HASH="$("$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["block_hash"])' "$WORK/init_locate.json")"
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
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint registerAgent --parameter-json "$WORK/register_orchestrator.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint registerAgent --parameter-json "$WORK/register_worker.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"

echo "==> [5/11] Fund 100 CCD root mandate (claim_grace_ms=$GRACE_MS) and extract finalized ROOT_ID"
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint createRoot --parameter-json "$WORK/root.json" --schema "$SCHEMA" --amount 100 --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
else
  concordium-client contract update "$CONTRACT_NAME" --entrypoint createRoot --parameter-json "$WORK/root.json" --schema "$SCHEMA" --amount 100 --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}" | tee "$WORK/create_root.txt"
  ROOT_TX="$(extract_tx_from_file "$WORK/create_root.txt")"
  ROOT_ID="$(locate_field "$ROOT_TX" '[e["id"] for e in d["events"] if e.get("kind")=="created"][0]')"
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
  concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/child.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}" | tee "$WORK/delegate.txt"
  CHILD_TX="$(extract_tx_from_file "$WORK/delegate.txt")"
  CHILD_ID="$(locate_field "$CHILD_TX" '[e["id"] for e in d["events"] if e.get("kind")=="created"][0]')"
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
  "evaluator": null,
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

echo "==> [7/11] Adversarial checks: reject 50 CCD overspend (-15) & evaluator substitution (-12)"
expect_reject "50 CCD overspend" "BudgetExceeded|code -15" "$WORK/overspend.txt" \
  concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/overspend.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"
expect_reject "evaluator substitution" "Unauthorized|code -12" "$WORK/bad_evaluator.txt" \
  concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/bad_evaluator.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"

echo "==> [8/11] Execute real repo-audit service, verify deliverable, build finalized 132-byte voucher, redeem & reject replay"
if [[ "$EXECUTE" -eq 0 ]]; then
  echo "[dry-run] worker executes repo_audit_service on contracts/mandate/src; evaluator independently verifies every SHA-256"
  echo "[dry-run] vouchers_from_snapshot() builds executable 132-byte SettlementVoucher (deadline=$VOUCHER_DEADLINE)"
  echo "[dry-run] external --voucher-signer-cmd produces AccountSignatures -> worker submits settleWithVoucher -> replay rejected (-21)"
else
  # Produce & independently verify real artifact; build executable voucher from finalized v2 snapshot!
  PYTHONPATH="$REPO/backend" "$PY" - "$REPO" "$WORK" "$CONTRACT_INDEX" "$CHILD_ID" "$VOUCHER_DEADLINE" "$GRPC_URL" "$INDEXER" <<'PYEOF'
import json, sys
from pathlib import Path
from app.agents.repo_audit_service import AuditTask, evaluate_deliverable, execute_worker_task
from app.blockchain.indexer import fetch_snapshot
from app.blockchain.transactions import vouchers_from_snapshot
from app.chain import Snapshot

_, repo_s, work_s, idx_s, cid_s, deadline, ep, idx_bin = sys.argv
repo, work = Path(repo_s), Path(work_s)
task = AuditTask(task_id="mandate-src-audit", target_dir=repo / "contracts" / "mandate" / "src")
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
    concordium-client contract update "$CONTRACT_NAME" --entrypoint settleWithVoucher --parameter-json "$WORK/settle_voucher.json" --schema "$SCHEMA" --energy 100000 --sender "$WORKER" --no-confirm "${GRPC[@]}" | tee "$WORK/settle_voucher.txt"
    expect_reject "duplicate voucher replay" "DuplicateReceipt|code -21" "$WORK/voucher_replay.txt" \
      concordium-client contract update "$CONTRACT_NAME" --entrypoint settleWithVoucher --parameter-json "$WORK/settle_voucher.json" --schema "$SCHEMA" --energy 100000 --sender "$WORKER" --no-confirm "${GRPC[@]}"
  else
    concordium-client contract update "$CONTRACT_NAME" --entrypoint settle --parameter-json "$WORK/settle_direct.json" --schema "$SCHEMA" --energy 100000 --sender "$EVALUATOR" --no-confirm "${GRPC[@]}" | tee "$WORK/settle_direct.txt"
  fi
fi

printf '%s\n' "${ROOT_ID/DRYRUN_ROOT_ID/1}" >"$WORK/id_root.json"
printf '%s\n' "${CHILD_ID/DRYRUN_CHILD_ID/2}" >"$WORK/id_child.json"

echo "==> [9/11] Two-phase revocation: revoke ROOT_ID & assert premature close is blocked inside claim_grace_ms"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint revoke --parameter-json "$WORK/id_root.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
if [[ "$GRACE_MS" -gt 0 ]]; then
  expect_reject "premature close inside grace window" "NotClosable|code -23" "$WORK/premature_close.txt" \
    concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_child.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
fi

echo "==> [10/11] Wait for claim_grace_ms, close CHILD_ID & ROOT_ID and refund 75 CCD to owner"
if [[ "$EXECUTE" -eq 1 && "$GRACE_MS" -gt 0 ]]; then
  WAIT_SECS=$(( (GRACE_MS + 1999) / 1000 ))
  echo "Sleeping ${WAIT_SECS}s for claim_grace_ms to elapse..."
  sleep "$WAIT_SECS"
fi
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_child.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
if [[ "$EXECUTE" -eq 0 ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_root.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
else
  concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_root.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}" | tee "$WORK/close_root.txt"
  CLOSE_TX="$(extract_tx_from_file "$WORK/close_root.txt")"
  CLOSE_BLOCK_HEIGHT="$(locate_field "$CLOSE_TX" 'd["block_height"]')"
fi

echo "==> [11/11] Reconcile full execution via raw gRPC v2 event indexer (no placeholders)"
run_cmd "$ROOT/verify_v2.sh" "$CONTRACT_INDEX" "$INIT_BLOCK_HEIGHT" "$CLOSE_BLOCK_HEIGHT"
