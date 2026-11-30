#!/usr/bin/env bash
# Verify any MandateGraph v1 or v2 contract deployment over raw Concordium gRPC v2.
#
# Usage:
#   ./verify_v2.sh <contract_index>
#   ./verify_v2.sh <contract_index> <from_height> <to_height>
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <contract_index> [from_height to_height]" >&2
  exit 2
fi

INDEX="$1"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
INDEXER_DIR="$ROOT/indexer"

BIN=""
if [[ -x "$INDEXER_DIR/target/release/mandate-indexer" ]]; then
  BIN="$INDEXER_DIR/target/release/mandate-indexer"
elif [[ -x "$INDEXER_DIR/target/debug/mandate-indexer" ]]; then
  BIN="$INDEXER_DIR/target/debug/mandate-indexer"
else
  echo "==> Building mandate-indexer"
  (cd "$INDEXER_DIR" && cargo build)
  BIN="$INDEXER_DIR/target/debug/mandate-indexer"
fi

echo "==> Snapshot of contract <$INDEX, 0> at last finalized block"
"$BIN" snapshot --contract "$INDEX"

if [[ $# -ge 3 ]]; then
  FROM_H="$2"
  TO_H="$3"
  echo "==> Dynamic gRPC v2 event replay & reconciliation ($FROM_H..=$TO_H)"
  "$BIN" replay --contract "$INDEX" --from-height "$FROM_H" --to-height "$TO_H"
fi
