#!/usr/bin/env bash
set -euo pipefail
set -C
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
out=dist/run
export RFF_ARM_TRIAL=1 RFF_TEST_IMAGE=local/rff-editor:dev
export RFF_PACKAGES="$PWD/$out/packages"
digest() { shasum -a 256 "$RFF_PACKAGES/$1" | cut -d' ' -f1; }
BASE_DIGEST=$(digest base)
export BASE_DIGEST W16_DIGEST W17_DIGEST
case ${1:?w16, io or w17} in
w16)
  W16_DIGEST=$(digest w16)
  export W16_MODE=full W16_POLICY=linked W16_ROUND=1
  for n in 1 2 3 4 5; do
    echo "ahead $n"
    dir=$out/$n
    mkdir -p "$dir/volume"
    ln -s "$RFF_PACKAGES" "$dir/packages"
    for group in ahead safety; do
      W16_GROUP=$group RFF_PUT_HASH=ahead RFF_ARM_VOLUME=1 bash lab/cluster.sh single N1 w16 >"$dir/volume/N1-$group.log" 2>&1
    done
  done ;;
io)
  for route in A B; do
    mkdir -p "$out/$route"
    for n in 1 2; do
      echo "dispatch $route $n"
      RFF_ROLES=dispatch bash lab/cluster.sh volumes "$route" storage "$n" costs >"$out/$route/volumes-$n.log" 2>&1
    done
  done ;;
w17)
  W17_DIGEST=$(digest w17)
  export W17_MODE=full W17_SMART=interior
  for n in 1 2 3; do
    echo "interior $n"
    export W17_ROUND=$((1+(n-1)%2))
    bash lab/cluster.sh memory A w17client >"$out/$n/A-$W17_ROUND.log" 2>&1
  done ;;
*) exit 2 ;;
esac
