#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
out=dist/lean
if [[ $1 == guard ]]; then out=dist/guard; fi
export RFF_ARM_TRIAL=1 RFF_PACKAGES="$PWD/$out/packages" RFF_TEST_IMAGE=local/rff-editor:dev
digest() { shasum -a 256 "$RFF_PACKAGES/$1" | cut -d' ' -f1; }
BASE_DIGEST=$(digest base)
W16_DIGEST=$(digest w16)
W17_DIGEST=$(digest w17)
export BASE_DIGEST W16_DIGEST W17_DIGEST
case $1 in
  park)
    export W17_MODE=full W17_SMART=park
    for W17_ROUND in 1 2; do
      export W17_ROUND
      bash lab/cluster.sh memory A w17client >"$out/A-$W17_ROUND.log" 2>&1
    done ;;
  early|guard)
    export W16_MODE=full W16_POLICY=linked W16_ROUND=1
    mkdir -p "$out/volume"
    for route in N1 A; do
      layout=memory
      dir=$out
      export RFF_ARM_VOLUME=0
      if [[ $route == N1 ]]; then layout=single; dir+=/volume; RFF_ARM_VOLUME=1; fi
      if [[ $1 == guard ]]; then
        W16_GROUP=guard bash lab/cluster.sh "$layout" "$route" w16 >"$dir/$route-guard.log" 2>&1
        W16_GROUP=safety RFF_PUT_HASH=early bash lab/cluster.sh "$layout" "$route" w16 >"$dir/$route-safety.log" 2>&1
        continue
      fi
      for n in 1 2; do
        W16_GROUP=early bash lab/cluster.sh "$layout" "$route" w16 >"$dir/$route-early$n.log" 2>&1
      done
      W16_GROUP=safety RFF_PUT_HASH=probe bash lab/cluster.sh "$layout" "$route" w16 >"$dir/$route-safety.log" 2>&1
    done ;;
  *) exit 2 ;;
esac
