#!/usr/bin/env bash
# Run one experimental cell on Server A. Logs metadata to data/cells.csv.
# Usage: ./run_cell.sh C01 cpu vm01 "stress-ng --cpu 0 --cpu-load 25 --timeout 300s"
set -euo pipefail
CELL_ID=${1:?missing cell id}
CATEGORY=${2:?missing category}
GUEST=${3:?missing guest}
CMD=${4:?missing command}

THESIS_DIR=${THESIS_DIR:-/srv/thesis}
mkdir -p "$THESIS_DIR/data"
CSV="$THESIS_DIR/data/cells.csv"
[[ -f $CSV ]] || echo "cell_id,category,guest,host,start,stop,command" > "$CSV"

start_iso=$(date --utc +%Y-%m-%dT%H:%M:%SZ); start_s=$(date +%s)

case "$GUEST" in
  vm01)  ssh ubuntu@192.168.1.215 "$CMD" ;;
  lxc01) pct exec 201 -- bash -lc "$CMD" ;;
  host)  bash -c "$CMD" ;;
  *)     echo "unknown guest: $GUEST" >&2; exit 1 ;;
esac

stop_iso=$(date --utc +%Y-%m-%dT%H:%M:%SZ); stop_s=$(date +%s)
safe_cmd=${CMD//\"/\"\"}
echo "$CELL_ID,$CATEGORY,$GUEST,pve01,$start_iso,$stop_iso,\"$safe_cmd\"" >> "$CSV"
echo "[$CELL_ID] $((stop_s - start_s))s  $start_iso → $stop_iso"
