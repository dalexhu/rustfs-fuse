#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist/lean
for round in 1 2; do
  layouts=(single ram memory ram4 volumes)
  if [[ $round == 2 ]]; then layouts=(volumes ram4 memory ram single); fi
  for layout in "${layouts[@]}"; do
    route=A
    if [[ $layout =~ ^(single|ram)$ ]]; then route=N1; fi
    bash lab/cluster.sh "$layout" "$route" storage "$round" >"dist/lean/$layout-$round.log" 2>&1
  done
done
