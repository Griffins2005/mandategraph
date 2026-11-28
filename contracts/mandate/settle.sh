#!/usr/bin/env bash
# Pay 25 CCD from child mandate 2 to its holder.
# The configured evaluator account must sign. On this deployment that is owner.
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

python3.13 - <<'PY' >"$WORK/settle.json"
import json
print(json.dumps({
    "id": 2,
    "operation": 1,
    "cost": 25000000,
    "receipt": [17] + [0] * 31,
    "evidence": [34] + [0] * 31,
}))
PY

echo "Settling 25 CCD on mandate 2. The contract balance should fall from 100 CCD to 75 CCD."
concordium-client contract update mandategraph \
  --entrypoint settle \
  --parameter-json "$WORK/settle.json" \
  --schema "$SCHEMA" \
  --energy 100000 \
  --sender "$ACCOUNT" \
  --no-confirm \
  "${GRPC[@]}"
