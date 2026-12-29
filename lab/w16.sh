#!/usr/bin/env bash
# The candidate binary and both reference archives live in dist/packages.
set -euo pipefail
cd "$(dirname "$0")/.."
route=${1:?N1, A or proxy}
export W16_GROUP=${2:?safety, byte, short, empty, rewrite or regression or storage} W16_MODE=${3:-smoke}
case $route in N1) layout=single ;; A|proxy) layout=memory ;; *) exit 2 ;; esac
case $W16_GROUP in storage) [[ $route != N1 && $W16_MODE == smoke ]] || exit 2; export W16_POLICY=direct ;; safety|byte|empty|short|rewrite) ;; regression) [[ $route == N1 && $W16_MODE == smoke ]] ;; *) exit 2 ;; esac
case $W16_MODE in full) rounds=2 ;; smoke) rounds=1 ;; *) exit 2 ;; esac
export RFF_PACKAGES="$PWD/dist/packages" RFF_TEST_IMAGE=local/rff-w89:dev
export W11_SHA256=40553eee5ee6553790188f636d6a855a06344048f177201b2652e9527615f8e0
export W16_DIGEST=${W16_DIGEST:?expected SHA256 of test binary}
out=$PWD/dist/w16/$route-$W16_GROUP
mkdir -p dist/w16
mkdir "$out"
if [[ $W16_MODE == full ]]; then
  bash lab/native.sh --host-only >"$out/host.txt"
  echo "$GITHUB_RUN_ID $GITHUB_RUN_ATTEMPT $GITHUB_SHA $W16_DIGEST" >>"$out/host.txt"
fi
for ((i=1; i<=rounds; i++)); do
  export W16_ROUND=$i
  log="$out/$i.log"
  bash lab/cluster.sh "$layout" "$route" w16 >"$log" || { tail -18 "$log"; exit 1; }
  grep '^PASS ' "$log"
done
