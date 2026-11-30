#!/usr/bin/env bash
# Multi-account v2 MandateGraph deployment & proof script (DRY-RUN BY DEFAULT).
#
# Never touches the existing closed v1 contract (`mandategraph`, <13175,0>).
# Uses distinct contract/module names (`mandategraph_v2`) and requires FOUR
# distinct Concordium testnet accounts:
#   - owner        (funds root, registers agents, can revoke/close)
#   - orchestrator (root holder, delegates bounded child mandates)
#   - worker       (child holder, submits off-chain signed settleWithVoucher)
#   - evaluator    (signs off-chain SettlementVoucher payloads, never holds funds)
#
# Usage (safe dry-run — builds v2 Wasm/schema and prints planned calls):
#   ./deploy_v2.sh \
#     --owner <acct_or_addr> \
#     --orchestrator <acct_or_addr> \
#     --worker <acct_or_addr> \
#     --evaluator <acct_or_addr>
#
# To submit transactions on Concordium testnet, explicitly add `--execute`
# (accounts must be imported in concordium-client and funded with testnet CCD).
set -euo pipefail

EXECUTE=0
OWNER=""
ORCHESTRATOR=""
WORKER=""
EVALUATOR=""
MODULE_NAME="mandategraph_v2"
CONTRACT_NAME="mandategraph_v2"
GRACE_MS="60000"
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
    --grpc-ip) ENDPOINT="$2"; shift 2 ;;
    --grpc-port) PORT="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,22p' "$0"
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

# Enforce 4 distinct role accounts (refuse single-account reuse).
UNIQUE_COUNT="$(printf '%s\n' "$OWNER" "$ORCHESTRATOR" "$WORKER" "$EVALUATOR" | sort -u | wc -l | tr -d ' ')"
if [[ "$UNIQUE_COUNT" -ne 4 ]]; then
  echo "Error: v2 deployment requires 4 distinct accounts (owner, orchestrator, worker, evaluator)." >&2
  exit 2
fi

ROOT="$(cd "$(dirname "$0")" && pwd)"
WORK="$ROOT/.deploy-v2"
WASM="$WORK/mandate.wasm.v1"
SCHEMA="$WORK/schema.bin"
GRPC=(--grpc-ip "$ENDPOINT" --grpc-port "$PORT" --secure)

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

# Re-check resolved addresses are distinct when executing live.
UNIQUE_ADDRS="$(printf '%s\n' "$OWNER_ADDR" "$ORCH_ADDR" "$WORK_ADDR" "$EVAL_ADDR" | sort -u | wc -l | tr -d ' ')"
if [[ "$UNIQUE_ADDRS" -ne 4 ]]; then
  echo "Error: resolved account addresses must all be distinct." >&2
  exit 2
fi

echo "==> Building v2 Wasm module and embedded event schema"
(cd "$ROOT" && cargo concordium build --out "$WASM")
cargo concordium schema-base64 --module "$WASM" --out "$WORK/schema.b64"
base64 -d -i "$WORK/schema.b64" >"$SCHEMA"

EXPIRES="$(python3 -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))')"

cat >"$WORK/init.json" <<EOF
{
  "evaluator": "$EVAL_ADDR"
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

run_cmd() {
  if [[ "$EXECUTE" -eq 0 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

echo "==> Deployment plan (execute=$EXECUTE, contract=$CONTRACT_NAME)"
echo "    owner=$OWNER_ADDR"
echo "    orchestrator=$ORCH_ADDR"
echo "    worker=$WORK_ADDR"
echo "    evaluator=$EVAL_ADDR"
echo "    artifacts=$WORK"

run_cmd concordium-client module deploy "$WASM" \
  --name "$MODULE_NAME" \
  --sender "$OWNER" \
  "${GRPC[@]}"

run_cmd concordium-client contract init "$MODULE_NAME" \
  --contract mandate \
  --parameter-json "$WORK/init.json" \
  --schema "$SCHEMA" \
  --energy 100000 \
  --sender "$OWNER" \
  --name "$CONTRACT_NAME" \
  "${GRPC[@]}"

run_cmd concordium-client contract update "$CONTRACT_NAME" \
  --entrypoint registerAgent \
  --parameter-json "$WORK/register_orchestrator.json" \
  --schema "$SCHEMA" \
  --energy 100000 \
  --sender "$OWNER" \
  "${GRPC[@]}"

run_cmd concordium-client contract update "$CONTRACT_NAME" \
  --entrypoint registerAgent \
  --parameter-json "$WORK/register_worker.json" \
  --schema "$SCHEMA" \
  --energy 100000 \
  --sender "$OWNER" \
  "${GRPC[@]}"

run_cmd concordium-client contract update "$CONTRACT_NAME" \
  --entrypoint createRoot \
  --parameter-json "$WORK/root.json" \
  --schema "$SCHEMA" \
  --amount 100 \
  --energy 100000 \
  --sender "$OWNER" \
  "${GRPC[@]}"

run_cmd concordium-client contract update "$CONTRACT_NAME" \
  --entrypoint delegate \
  --parameter-json "$WORK/child.json" \
  --schema "$SCHEMA" \
  --energy 100000 \
  --sender "$ORCHESTRATOR" \
  "${GRPC[@]}"

echo "==> Next: sign a 124-byte SettlementVoucher off-chain with evaluator '$EVALUATOR' (see backend/app/blockchain/vouchers.py), submit 'settleWithVoucher' from worker '$WORKER', then run ./verify_v2.sh <index> <from_height> <to_height>."
