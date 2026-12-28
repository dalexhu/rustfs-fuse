#!/usr/bin/env bash
# One alpha.2 control lane per isolated VM. Never use a remote bucket.
set -euo pipefail
cd "$(dirname "$0")/.."
route=${1:?N1, A or proxy}
export W15_GROUP=${2:?workload group} W15_MODE=${3:-smoke}
case $route in N1) layout=single ;; A|proxy) layout=memory ;; *) exit 2 ;; esac
case $W15_GROUP in random|replace|spread|other) ;; *) exit 2 ;; esac
case $W15_MODE in full) rounds=2 ;; smoke) rounds=1 ;; *) exit 2 ;; esac
export RFF_PACKAGES="$PWD/dist/packages" RFF_TEST_IMAGE=local/rff-w89:dev
export W11_SHA256=40553eee5ee6553790188f636d6a855a06344048f177201b2652e9527615f8e0
out=$PWD/dist/w15/$route-$W15_GROUP
mkdir -p dist/w15
mkdir "$out"
if [[ $W15_MODE == full ]]; then
  bash lab/native.sh --host-only >"$out/host.txt"
  echo "$GITHUB_RUN_ID $GITHUB_RUN_ATTEMPT $GITHUB_SHA" >>"$out/host.txt"
  docker image inspect "$RFF_TEST_IMAGE" --format '{{.Architecture}} {{.Id}}' >>"$out/host.txt"
fi
for ((i=1; i<=rounds; i++)); do
  export W15_ROUND=$i
  log="$out/$i.log"
  bash lab/cluster.sh "$layout" "$route" w15 >"$log" || { tail -15 "$log"; exit 1; }
  grep '^PASS ' "$log"
done
