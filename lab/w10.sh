#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export RFF_PACKAGES="$PWD/dist/packages" RFF_TEST_IMAGE=local/rff-w89:dev
test -d "$RFF_PACKAGES"
out=$(mktemp -d "$PWD/dist/w10.XXXXXX")
echo "Evidence $out"
case ${1:-} in
  bench)
    for route in N1 A proxy; do
      layout=memory
      if [[ $route == N1 ]]; then layout=single; fi
      bash lab/cluster.sh "$layout" "$route" bench | tee "$out/$route.log"
      grep '^{"route":' "$out/$route.log" >> "$out/bench.jsonl"
    done
    python3 lab/summarize_w10.py "$out/bench.jsonl" ;;
  faults)
    bash lab/cluster.sh volumes w08 >"$out/gate.log" || {
      tail -10 "$out/gate.log"
      exit 1
    }
    grep '^{"run":' "$out/gate.log" >"$out/gate.jsonl"
    python3 lab/summarize_w08.py "$out/gate.jsonl"
    bash lab/cluster.sh volumes A faults | tee "$out/faults.log"
    grep '^{"case":' "$out/faults.log" >"$out/faults.jsonl"
    python3 lab/check_w10_faults.py "$out/faults.jsonl" ;;
  regression)
    bash lab/cluster.sh single N1 regression | tee "$out/N1.log"
    python3 lab/check_regression.py "$out/N1.log" ;;
  *) exit 2 ;;
esac
