#!/usr/bin/env bash
# Deploy the mandate module to Concordium testnet and run the first proof:
# fund a 100 CCD root, reserve a 60 CCD child, reject a 50 CCD overspend.
#
# One-time wallet setup:
#   1. Install Concordium Wallet for Web and create a testnet identity
#      with the Concordium testnet identity provider.
#   2. Request testnet CCD from the wallet (Activity -> Request CCD).
#   3. Export the account private key.
#   4. concordium-client config account import <file.export> --name owner
#   5. ./deploy.sh owner
set -euo pipefail

ACCOUNT="${1:-owner}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
WASM="$ROOT/mandate.wasm.v1"
WORK="$ROOT/.deploy"
GRPC=(--grpc-ip grpc.testnet.concordium.com --grpc-port 20000 --secure)

mkdir -p "$WORK"

if ! concordium-client account show "$ACCOUNT" "${GRPC[@]}" >"$WORK/account.txt" 2>&1; then
  cat "$WORK/account.txt"
  echo
  echo "Import a testnet account first:"
  echo "  concordium-client config account import <file.export> --name $ACCOUNT"
  exit 1
fi

ADDRESS="$(sed -n 's/^Address:[[:space:]]*//p' "$WORK/account.txt" | head -1)"
if [[ -z "$ADDRESS" ]]; then
  echo "Could not read an address from concordium-client account show."
  cat "$WORK/account.txt"
  exit 1
fi

echo "Sender $ACCOUNT ($ADDRESS)"
cargo concordium build --out "$WASM"
cargo concordium schema-base64 --module "$WASM" --out "$WORK/schema.b64"
base64 -d -i "$WORK/schema.b64" >"$WORK/schema.bin"
SCHEMA="$WORK/schema.bin"

MODULE_MAP="${HOME}/.config/concordium/contracts/moduleNames.map"
if [[ -f "$MODULE_MAP" ]] && grep -q '"mandategraph"' "$MODULE_MAP"; then
  echo "Module mandategraph is already on testnet. Skipping deploy."
else
  echo "Deploying module"
  concordium-client module deploy "$WASM" \
    --name mandategraph \
    --sender "$ACCOUNT" \
    --no-confirm \
    "${GRPC[@]}" | tee "$WORK/deploy.txt"
fi

EXPIRES="$(python3.13 -c 'from datetime import datetime, timedelta, timezone; print((datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))')"
printf '{\n  "evaluator": "%s"\n}\n' "$ADDRESS" >"$WORK/init.json"

CONTRACT_MAP="${HOME}/.config/concordium/contracts/contractNames.map"
if [[ -f "$CONTRACT_MAP" ]] && grep -q '"mandategraph"' "$CONTRACT_MAP"; then
  echo "Contract mandategraph is already initialized. Skipping init."
else
  echo "Initializing contract"
  concordium-client contract init mandategraph \
    --contract mandate \
    --parameter-json "$WORK/init.json" \
    --schema "$SCHEMA" \
    --energy 100000 \
    --sender "$ACCOUNT" \
    --name mandategraph \
    --no-confirm \
    "${GRPC[@]}" | tee "$WORK/init.txt"
fi

# registerAgent takes the account address itself as the parameter.
printf '"%s"\n' "$ADDRESS" >"$WORK/register.json"
if [[ -f "$WORK/registered" ]]; then
  echo "Sender is already registered as an agent. Skipping."
else
  echo "Registering sender as an agent"
  concordium-client contract update mandategraph \
    --entrypoint registerAgent \
    --parameter-json "$WORK/register.json" \
    --schema "$SCHEMA" \
    --energy 100000 \
    --sender "$ACCOUNT" \
    --no-confirm \
    "${GRPC[@]}" | tee "$WORK/register.txt"
  touch "$WORK/registered"
fi

printf '{\n  "holder": "%s",\n  "scope": 3,\n  "expires": "%s",\n  "delegable": true\n}\n' \
  "$ADDRESS" "$EXPIRES" >"$WORK/root.json"
echo "Funding a 100 CCD root. The fresh instance assigns it id 1."
concordium-client contract update mandategraph \
  --entrypoint createRoot \
  --parameter-json "$WORK/root.json" \
  --schema "$SCHEMA" \
  --amount 100 \
  --energy 100000 \
  --sender "$ACCOUNT" \
  --no-confirm \
  "${GRPC[@]}" | tee "$WORK/root.txt"

printf '{\n  "parent": 1,\n  "holder": "%s",\n  "scope": 1,\n  "budget": 60000000,\n  "expires": "%s",\n  "delegable": false\n}\n' \
  "$ADDRESS" "$EXPIRES" >"$WORK/child.json"
echo "Reserving a 60 CCD child from that root"
concordium-client contract update mandategraph \
  --entrypoint delegate \
  --parameter-json "$WORK/child.json" \
  --schema "$SCHEMA" \
  --energy 100000 \
  --sender "$ACCOUNT" \
  --no-confirm \
  "${GRPC[@]}" | tee "$WORK/child.txt"

printf '{\n  "parent": 1,\n  "holder": "%s",\n  "scope": 1,\n  "budget": 50000000,\n  "expires": "%s",\n  "delegable": false\n}\n' \
  "$ADDRESS" "$EXPIRES" >"$WORK/overspend.json"
echo "Requesting 50 CCD more. 40 CCD remains, so the chain should reject BudgetExceeded."
set +e
concordium-client contract update mandategraph \
  --entrypoint delegate \
  --parameter-json "$WORK/overspend.json" \
  --schema "$SCHEMA" \
  --energy 100000 \
  --sender "$ACCOUNT" \
  --no-confirm \
  "${GRPC[@]}" | tee "$WORK/overspend.txt"
status=$?
set -e

if [[ "$status" -eq 0 ]]; then
  echo "Overspend was accepted. That is a protocol failure."
  exit 1
fi
if ! grep -q -e "BudgetExceeded" -e "code -15" "$WORK/overspend.txt"; then
  echo "The overspend was rejected, but not with BudgetExceeded. See $WORK/overspend.txt"
  exit 1
fi

echo "Testnet proof complete. Module and contract are named mandategraph."
echo "Logs are in $WORK"
