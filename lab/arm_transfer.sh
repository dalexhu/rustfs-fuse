#!/usr/bin/env bash
# One host. Keep transfer measurements separate from the original ARM64 trials.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
out=dist/transfer
export RFF_ARM_TRIAL=1 RFF_PACKAGES="$PWD/$out/packages" RFF_TEST_IMAGE=local/rff-editor:dev
digest() { shasum -a 256 "$RFF_PACKAGES/$1" | cut -d' ' -f1; }
BASE_DIGEST=$(digest base)
W16_DIGEST=$(digest w16)
W17_DIGEST=$(digest w17)
export BASE_DIGEST W16_DIGEST W17_DIGEST
case $1 in
  hash|volume)
    export W16_MODE=full W16_POLICY=linked W16_GROUP=hash W16_ROUND=1 RFF_ARM_VOLUME=0
    if [[ $1 == volume ]]; then
      RFF_ARM_VOLUME=1
      out+=/volume
      mkdir -p "$out"
    fi
    for route in N1 A; do
      layout=memory
      if [[ $route == N1 ]]; then layout=single; fi
      W16_GROUP=hash bash lab/cluster.sh "$layout" "$route" w16 >"$out/$route-hash.log" 2>&1
      if [[ $1 == volume ]]; then
        W16_GROUP=safety RFF_PUT_HASH=reuse bash lab/cluster.sh "$layout" "$route" w16 >"$out/$route-safety.log" 2>&1
      fi
    done ;;
  reuse)
    export W17_MODE=full W17_SMART=reuse
    for W17_ROUND in 1 2; do
      export W17_ROUND
      bash lab/cluster.sh memory A w17client >"$out/A-$W17_ROUND.log" 2>&1
    done ;;
  *) exit 2 ;;
esac
