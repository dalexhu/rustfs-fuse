#!/usr/bin/env bash
# Compare a larger conditional PUT in the same disposable Btrfs layout.
set -euo pipefail
set -C
cd "$(dirname "$0")/.."
export RFF_ROLES=dispatch RFF_PAYLOAD_MIB=8
for route in B A; do
  n=1
  if [[ $route == B ]]; then n=2; fi
  echo "8 MiB $route"
  mkdir -p "dist/run/large/$route"
  bash lab/cluster.sh volumes "$route" storage "$n" costs >"dist/run/large/$route/volumes-$n.log" 2>&1
done
