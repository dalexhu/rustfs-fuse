#!/usr/bin/env bash
# Independent clusters, serialized on a single local ARM64 Docker host.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
export RFF_ARM_TRIAL=1 RFF_TEST_IMAGE=local/rff-editor:dev
out=dist/trim
if [[ ${1:-} == --confirm ]]; then out=dist/confirm; fi
export RFF_PACKAGES="$PWD/$out/packages"
digest() { shasum -a 256 "$RFF_PACKAGES/$1" | cut -d' ' -f1; }
BASE_DIGEST=$(digest base)
W17_DIGEST=$(digest w17)
export BASE_DIGEST W16_DIGEST W17_DIGEST
export W17_MODE=full W17_SMART=aligned W16_MODE=full W16_POLICY=linked W16_ROUND=1
if [[ ${1:-} == --confirm ]]; then
  W17_ROUND=2 bash lab/cluster.sh memory A w17client >"$out/A-2.log" 2>&1
  exit
fi
W16_DIGEST=$(digest w16)
manifest="$out/clients.sha256"
( cd "$RFF_PACKAGES"; shasum -a 256 base w16 w17 ) >"$manifest"
for round in 1 2 3; do
  dir="$out/$round"
  mkdir "$dir" "$dir/volume"
  ln -s "$RFF_PACKAGES" "$dir/packages"
  case $round in
    1) tasks=(N1 park) ;;
    2) tasks=(park N1) ;;
    3) tasks=(N1 park) ;;
  esac
  for route in "${tasks[@]}"; do
    echo "round $round $route"
    (cd "$RFF_PACKAGES"; shasum -a 256 -c "$OLDPWD/$manifest")
    if [[ $route == park ]]; then
      export W17_ROUND=$((1+(round-1)%2))
      bash lab/cluster.sh memory A w17client >"$dir/A-$W17_ROUND.log" 2>&1
      continue
    fi
    dest=$dir/volume
    W16_GROUP=pool RFF_ARM_VOLUME=1 bash lab/cluster.sh single N1 w16 >"$dest/$route-pool.log" 2>&1
    W16_GROUP=safety RFF_PUT_HASH=pool RFF_ARM_VOLUME=1 bash lab/cluster.sh single N1 w16 >"$dest/$route-safety.log" 2>&1
  done
done
(cd "$RFF_PACKAGES"; shasum -a 256 -c "$OLDPWD/$manifest")
