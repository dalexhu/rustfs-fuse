#!/usr/bin/env bash
# Fail closed on missing/duplicate races, stale first reads or partial execution.
set -euo pipefail
cd "$(dirname "$0")/.."
export RFF_PACKAGES="$PWD/dist/packages" RFF_TEST_IMAGE=local/rff-w89:dev
test -d "$RFF_PACKAGES"
out=$(mktemp -d "$PWD/dist/write-tests.XXXXXX")
echo "Evidence $out"
bash lab/cluster.sh memory w08 >"$out/contract.log" || {
  tail -12 "$out/contract.log"
  exit 1
}
grep '^{"run":' "$out/contract.log" >"$out/races.jsonl"
grep -E '^PASS|onlineDisks|standardSCParity' "$out/contract.log"
python3 lab/summarize_w08.py "$out/races.jsonl" | tee "$out/summary.md"
bash lab/cluster.sh single N1 | tee "$out/N1.log"
for route in A proxy; do
  bash lab/cluster.sh memory "$route" | tee "$out/$route.log"
done
python3 lab/check_w09.py "$out"
