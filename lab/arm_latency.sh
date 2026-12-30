#!/usr/bin/env bash
# Inside a local ARM64 Docker lab, with release-profile binaries in dist/arm/packages.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
export RFF_ARM_TRIAL=1 RFF_PACKAGES="$PWD/dist/arm/packages" RFF_TEST_IMAGE=local/rff-editor:dev
digest() { shasum -a 256 "$RFF_PACKAGES/$1" | cut -d' ' -f1; }
if [[ $1 == cross ]]; then RFF_PACKAGES="$PWD/dist/cross/packages"; fi
BASE_DIGEST=$(digest base)
export BASE_DIGEST
mkdir -p dist/arm
case $1 in
  w17|cross)
    W17_DIGEST=$(digest w17)
    export W17_DIGEST W17_MODE=full W17_SMART=8
    out=dist/arm
    if [[ $1 == cross ]]; then W17_SMART=9; out=dist/cross; fi
    for W17_ROUND in 1 2; do
      export W17_ROUND
      bash lab/cluster.sh memory A w17client >"$out/A-$W17_ROUND.log" 2>&1
    done ;;
  w16|volume|extended)
    export RFF_ARM_VOLUME=0
    if [[ $1 == volume ]]; then export RFF_ARM_VOLUME=1; mkdir -p dist/arm/volume; fi
    out=dist/arm
    if [[ $1 == volume ]]; then out+=/volume; fi
    W16_DIGEST=$(digest w16)
    export W16_DIGEST W16_MODE=full W16_POLICY=linked W16_ROUND=1
    if [[ $1 == extended ]]; then
      export W16_GROUP=extended
      for RFF_ARM_VOLUME in 0 1; do
        bash lab/cluster.sh single N1 w16 >"$out/extended-$RFF_ARM_VOLUME.log" 2>&1
      done
      exit 0
    fi
    for route in N1 A; do
      layout=memory
      if [[ $route == N1 ]]; then layout=single; fi
      for W16_GROUP in local safety; do
        export W16_GROUP
        bash lab/cluster.sh "$layout" "$route" w16 >"$out/$route-$W16_GROUP.log" 2>&1
      done
    done ;;
  *) exit 2 ;;
esac
