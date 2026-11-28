#!/usr/bin/env bash
# Finish the funded tree on contract 13175.
# Revoke the root, close the child so its 25 CCD spend stays charged and the
# unused 35 CCD reservation returns to the root, then close the root and
# transfer the remaining 75 CCD to the owner. Each step asks for the signing
# password. Safe to run again: a step that is already done is skipped.
set -euo pipefail

ACCOUNT="${1:-owner}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
WORK="$ROOT/.deploy"
SCHEMA="$WORK/schema.bin"
GRPC=(--grpc-ip grpc.testnet.concordium.com --grpc-port 20000 --secure)

if [[ ! -f "$SCHEMA" ]]; then
  echo "Missing $SCHEMA. Run ./deploy.sh once so the schema is extracted."
  exit 1
fi

mandate() {
  printf '%s\n' "$1" >"$WORK/id.json"
  concordium-client "${GRPC[@]}" contract invoke mandategraph \
    --entrypoint getMandate \
    --parameter-json "$WORK/id.json" \
    --schema "$SCHEMA" \
    --energy 10000
}

update_id() {
  local entrypoint="$1"
  local id="$2"
  printf '%s\n' "$id" >"$WORK/id.json"
  echo "Sending ${entrypoint} for mandate ${id}."
  concordium-client contract update mandategraph \
    --entrypoint "$entrypoint" \
    --parameter-json "$WORK/id.json" \
    --schema "$SCHEMA" \
    --energy 100000 \
    --sender "$ACCOUNT" \
    --no-confirm \
    "${GRPC[@]}"
}

root_state="$(mandate 1)"
if [[ "$root_state" != *'"revoked": true'* ]]; then
  update_id revoke 1
else
  echo "Mandate 1 is already revoked."
fi

child_state="$(mandate 2)"
if [[ "$child_state" != *'"closed": true'* ]]; then
  update_id close 2
else
  echo "Mandate 2 is already closed."
fi

root_state="$(mandate 1)"
if [[ "$root_state" != *'"closed": true'* ]]; then
  update_id close 1
else
  echo "Mandate 1 is already closed."
fi

echo "Refund complete. The contract should hold 0 CCD. 75 CCD returns to the owner. Mandate 2 keeps the 25 CCD already paid."
