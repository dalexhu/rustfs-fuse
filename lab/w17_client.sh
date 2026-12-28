#!/usr/bin/env bash
# This binary exists only for the opt-in lab. It is never a release asset.
set -euo pipefail
cd "$(dirname "$0")/.."
route=${1:?N1, A or proxy}
case $route in N1) layout=single ;; A|proxy) layout=memory ;; *) exit 2 ;; esac
export W17_MODE=full RFF_PACKAGES="$PWD/dist/packages" RFF_TEST_IMAGE=local/rff-w89:dev
export W11_SHA256=40553eee5ee6553790188f636d6a855a06344048f177201b2652e9527615f8e0
export W17_DIGEST=${W17_DIGEST:?expected SHA256 of lab binary}
out=$PWD/dist/w17client/$route
mkdir -p dist/w17client
mkdir "$out"
bash lab/native.sh --host-only >"$out/host.txt"
echo "$GITHUB_RUN_ID $GITHUB_RUN_ATTEMPT $GITHUB_SHA $W17_DIGEST" >>"$out/host.txt"
for i in 1 2; do
  export W17_ROUND=$i
  log="$out/$i.log"
  bash lab/cluster.sh "$layout" "$route" w17client >"$log" || { tail -15 "$log"; exit 1; }
  grep '^PASS ' "$log"
done
