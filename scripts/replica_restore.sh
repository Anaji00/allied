#!/usr/bin/env bash
# Restore the live copy (Litestream replica) into a NEW database file. It never overwrites an existing file and never touches the live database.
# Usage: scripts/replica_restore.sh <replica folder> <new file> [timestamp]
#   timestamp (optional): restore to a point in time, for example 2026-11-28T09:30:00Z
# Check the result (row counts, integrity) before swapping anything; stop the app first if you do swap.
set -euo pipefail
src="${1:?replica folder}"
out="${2:?new database file}"
at="${3:-}"
if [ -e "$out" ]; then
  echo "Refusing: $out already exists."
  exit 1
fi
dir="$(dirname "$(realpath "$out")")"
name="$(basename "$out")"
args=(restore -o "/restore/$name")
if [ -n "$at" ]; then
  args+=(-timestamp "$at")
fi
docker run --rm -v "$dir:/restore" -v "$(realpath "$src"):/replica:ro" litestream/litestream:0.3.13 "${args[@]}" file:///replica
python3 - "$out" <<'PY'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
print("integrity:", c.execute("pragma integrity_check").fetchone()[0])
PY
