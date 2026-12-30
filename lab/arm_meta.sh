#!/usr/bin/env bash
# Run suites serially to keep timing windows isolated on the same VM.
set -euo pipefail
set -C  # Preserve completed raw logs on accidental reruns.
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
out=dist/meta
export RFF_ARM_TRIAL=1 RFF_TEST_IMAGE=local/rff-editor:dev
if [[ ${1:-} == tail ]]; then out=dist/tail; fi
export RFF_PACKAGES="$PWD/$out/packages"
digest() { shasum -a 256 "$RFF_PACKAGES/$1" | cut -d' ' -f1; }
BASE_DIGEST=$(digest base)
if [[ $1 != tail ]]; then W16_DIGEST=$(digest w16); fi
W17_DIGEST=$(digest w17)
export BASE_DIGEST W16_DIGEST W17_DIGEST
export W16_MODE=full W16_POLICY=linked W16_ROUND=1
case ${1:?w16, meta, rotate, w17 or tail} in
w16)
  for n in 1 2 3 4 5; do
    echo "pool $n"
    dir=$out/$n
    mkdir -p "$dir/volume"
    ln -s "$RFF_PACKAGES" "$dir/packages"
    for group in pool safety; do
      W16_GROUP=$group RFF_PUT_HASH=pool RFF_ARM_VOLUME=1 bash lab/cluster.sh single N1 w16 >"$dir/volume/N1-$group.log" 2>&1
    done
  done ;;
meta)
  mkdir -p dist/costs
  for n in 1 2; do
    echo "metadata $n"
    RFF_ROLES=meta bash lab/cluster.sh volumes A storage "$n" costs >"dist/costs/volumes-$n.log" 2>&1
  done ;;
rotate)
  mkdir -p dist/rotate
  for n in 1 2; do
    echo "writer B $n"
    RFF_ROLES=meta bash lab/cluster.sh volumes B storage "$n" costs >"dist/rotate/volumes-$n.log" 2>&1
  done ;;
tail)
  export W17_MODE=full W17_SMART=tail
  for n in 1 2; do
    mkdir "$out/$n"
    ln -s "$RFF_PACKAGES" "$out/$n/packages"
    W17_ROUND=$n bash lab/cluster.sh memory A w17client >"$out/$n/A-$n.log" 2>&1
  done ;;
w17)
  for n in 1 2 3; do
    echo "copy $n"
    export W17_ROUND=$((1+(n-1)%2))
    W17_MODE=full W17_SMART=slots bash lab/cluster.sh memory A w17client >"$out/$n/A-$W17_ROUND.log" 2>&1
  done ;;
*) exit 2 ;;
esac
