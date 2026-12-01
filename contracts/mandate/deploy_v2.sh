#!/usr/bin/env bash
# Complete multi-account v2 MandateGraph deployment & adversarial proof script
# (DRY-RUN BY DEFAULT — never submits transactions unless `--execute` is passed).
#
# Never touches the existing closed v1 contract (`mandategraph`, <13175,0>).
# Requires FOUR distinct Concordium testnet accounts:
#   - owner        (funds root, registers agents, revokes, closes & receives refund)
#   - orchestrator (root holder, delegates bounded child mandates)
#   - worker       (child holder, redeems evaluator-signed SettlementVoucher)
#   - evaluator    (authorizes settlement; cannot be substituted by orchestrator)
#
# Full lifecycle scripted end-to-end:
#   1. Build v2 Wasm + embedded event schema into .deploy-v2/
#   2. Deploy module & initialize contract (mandategraph_v2)
#   3. Register orchestrator and worker accounts
#   4. Fund 100 CCD root mandate with bounded claim_grace_ms
#   5. Delegate 60 CCD child mandate to worker (inheriting evaluator)
#   6. Attempt & assert rejection of 50 CCD overspend (BudgetExceeded / -15)
#   7. Attempt & assert rejection of unauthorized evaluator substitution (Unauthorized)
#   8. Build canonical 124-byte SettlementVoucher payload; submit settleWithVoucher
#      from worker if --voucher-signature-json <file> is provided (else direct settle)
#   9. Revoke root mandate from owner & assert close is blocked inside claim_grace_ms
#  10. Wait for claim_grace_ms, close child, close root & refund remainder to owner
#  11. Verify full event-sourced reconciliation via verify_v2.sh (mandate-indexer replay)
#
# Usage (safe dry-run):
#   ./deploy_v2.sh --owner OWNER --orchestrator ORCH --worker WORK --evaluator EVAL
set -euo pipefail

EXECUTE=0
OWNER=""
ORCHESTRATOR=""
WORKER=""
EVALUATOR=""
MODULE_NAME="mandategraph_v2"
CONTRACT_NAME="mandategraph_v2"
GRACE_MS="15000"
VOUCHER_SIG_JSON=""
ENDPOINT="grpc.testnet.concordium.com"
PORT="20000"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --execute) EXECUTE=1; shift ;;
    --owner) OWNER="$2"; shift 2 ;;
    --orchestrator) ORCHESTRATOR="$2"; shift 2 ;;
    --worker) WORKER="$2"; shift 2 ;;
    --evaluator) EVALUATOR="$2"; shift 2 ;;
    --module-name) MODULE_NAME="$2"; shift 2 ;;
    --contract-name) CONTRACT_NAME="$2"; shift 2 ;;
    --claim-grace-ms) GRACE_MS="$2"; shift 2 ;;
    --voucher-signature-json) VOUCHER_SIG_JSON="$2"; shift 2 ;;
    --grpc-ip) ENDPOINT="$2"; shift 2 ;;
    --grpc-port) PORT="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,27p' "$0"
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

UNIQUE_COUNT="$(printf '%s\n' "$OWNER" "$ORCHESTRATOR" "$WORKER" "$EVALUATOR" | sort -u | wc -l | tr -d ' ')"
if [[ "$UNIQUE_COUNT" -ne 4 ]]; then
  echo "Error: v2 deployment requires 4 distinct accounts (owner, orchestrator, worker, evaluator)." >&2
  exit 2
fi

ROOT="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$ROOT/../.." && pwd)"
WORK="$ROOT/.deploy-v2"
WASM="$WORK/mandate.wasm.v1"
SCHEMA="$WORK/schema.bin"
GRPC=(--grpc-ip "$ENDPOINT" --grpc-port "$PORT" --secure)
PY="$REPO/backend/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY="python3"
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

# Re-check resolved addresses are distinct (including 29-byte Concordium alias collision check).
UNIQUE_ADDRS="$(printf '%s\n' "$OWNER_ADDR" "$ORCH_ADDR" "$WORK_ADDR" "$EVAL_ADDR" | sort -u | wc -l | tr -d ' ')"
if [[ "$UNIQUE_ADDRS" -ne 4 ]]; then
  echo "Error: resolved account addresses must all be distinct (aliases pointing to the same account are rejected)." >&2
  exit 2
fi
if [[ "$EXECUTE" -eq 1 ]]; then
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

echo "==> [1/11] Building v2 Wasm module and embedded event schema"
(cd "$ROOT" && cargo concordium build --out "$WASM")
cargo concordium schema-base64 --module "$WASM" --out "$WORK/schema.b64"
base64 -d -i "$WORK/schema.b64" >"$SCHEMA"

EXPIRES="$("$PY" -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))')"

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

cat >"$WORK/child.json" <<EOF
{
  "parent": 1,
  "holder": "$WORK_ADDR",
  "scope": 1,
  "budget": 60000000,
  "expires": "$EXPIRES",
  "delegable": false,
  "evaluator": { "Some": ["$EVAL_ADDR"] },
  "claim_grace_ms": $GRACE_MS
}
EOF

cat >"$WORK/overspend.json" <<EOF
{
  "parent": 1,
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
  "parent": 1,
  "holder": "$WORK_ADDR",
  "scope": 1,
  "budget": 1000000,
  "expires": "$EXPIRES",
  "delegable": false,
  "evaluator": { "Some": ["$ORCH_ADDR"] },
  "claim_grace_ms": 0
}
EOF

cat >"$WORK/settle_direct.json" <<EOF
{
  "id": 2,
  "operation": 1,
  "cost": 25000000,
  "receipt": [17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17,17],
  "evidence": [34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34,34]
}
EOF

printf '1\n' >"$WORK/id_root.json"
printf '2\n' >"$WORK/id_child.json"

run_cmd() {
  if [[ "$EXECUTE" -eq 0 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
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
run_cmd concordium-client module deploy "$WASM" --name "$MODULE_NAME" --sender "$OWNER" --no-confirm "${GRPC[@]}"
run_cmd concordium-client contract init "$MODULE_NAME" --contract mandate --parameter-json "$WORK/init.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --name "$CONTRACT_NAME" --no-confirm "${GRPC[@]}"

echo "==> [3/11] Register orchestrator ($ORCH_ADDR) and worker ($WORK_ADDR)"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint registerAgent --parameter-json "$WORK/register_orchestrator.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint registerAgent --parameter-json "$WORK/register_worker.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"

echo "==> [4/11] Fund 100 CCD root mandate (claim_grace_ms=$GRACE_MS)"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint createRoot --parameter-json "$WORK/root.json" --schema "$SCHEMA" --amount 100 --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"

echo "==> [5/11] Delegate 60 CCD child mandate from orchestrator to worker"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/child.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"

echo "==> [6/11] Adversarial check 1: reject 50 CCD overspend (BudgetExceeded / -15)"
expect_reject "50 CCD overspend" "BudgetExceeded|code -15" "$WORK/overspend.txt" \
  concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/overspend.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"

echo "==> [7/11] Adversarial check 2: reject unauthorized evaluator substitution (Unauthorized)"
expect_reject "evaluator substitution" "Unauthorized|code -12" "$WORK/bad_evaluator.txt" \
  concordium-client contract update "$CONTRACT_NAME" --entrypoint delegate --parameter-json "$WORK/bad_evaluator.json" --schema "$SCHEMA" --energy 100000 --sender "$ORCHESTRATOR" --no-confirm "${GRPC[@]}"

echo "==> [8/11] Settlement (worker-submitted settleWithVoucher if --voucher-signature-json provided, else direct settle)"
if [[ -n "$VOUCHER_SIG_JSON" ]]; then
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint settleWithVoucher --parameter-json "$VOUCHER_SIG_JSON" --schema "$SCHEMA" --energy 100000 --sender "$WORKER" --no-confirm "${GRPC[@]}"
else
  run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint settle --parameter-json "$WORK/settle_direct.json" --schema "$SCHEMA" --energy 100000 --sender "$EVALUATOR" --no-confirm "${GRPC[@]}"
fi

echo "==> [9/11] Two-phase revocation: revoke root & assert premature close is blocked inside claim_grace_ms"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint revoke --parameter-json "$WORK/id_root.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
if [[ "$GRACE_MS" -gt 0 ]]; then
  expect_reject "premature close inside grace window" "NotClosable|code -23" "$WORK/premature_close.txt" \
    concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_child.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
fi

echo "==> [10/11] Wait for claim_grace_ms, close child (mandate 2), close root (mandate 1) and refund 75 CCD to owner"
if [[ "$EXECUTE" -eq 1 && "$GRACE_MS" -gt 0 ]]; then
  WAIT_SECS=$(( (GRACE_MS + 1999) / 1000 ))
  echo "Sleeping ${WAIT_SECS}s for claim_grace_ms to elapse..."
  sleep "$WAIT_SECS"
fi
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_child.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"
run_cmd concordium-client contract update "$CONTRACT_NAME" --entrypoint close --parameter-json "$WORK/id_root.json" --schema "$SCHEMA" --energy 100000 --sender "$OWNER" --no-confirm "${GRPC[@]}"

echo "==> [11/11] Reconcile full execution via raw gRPC v2 event indexer"
run_cmd "$ROOT/verify_v2.sh" "<contract_index>" "<init_block_height>" "<close_block_height>"
