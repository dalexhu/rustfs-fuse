#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist/costs
for round in 1 2; do
  layouts=(single ram ram4 volumes)
  if [[ $round == 2 ]]; then layouts=(volumes ram4 ram single); fi
  for layout in "${layouts[@]}"; do
    log="dist/costs/$layout-$round.log"
    if [[ -f $log ]] && grep -q '^PASS cleanup ' "$log" && grep -q '^PASS verified conditional' "$log"; then continue; fi
    route=A
    if [[ $layout =~ ^(single|ram)$ ]]; then route=N1; fi
    echo "$layout $round"
    bash lab/cluster.sh "$layout" "$route" storage "$round" costs >"$log" 2>&1
  done
done
