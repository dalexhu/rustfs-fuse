#!/usr/bin/env bash
# Independent clusters, serialized on a single local ARM64 Docker host.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
export RFF_ARM_TRIAL=1 RFF_TEST_IMAGE=local/rff-editor:dev
export RFF_PACKAGES="$PWD/dist/guard/packages"
digest() { shasum -a 256 "$RFF_PACKAGES/$1" | cut -d' ' -f1; }
BASE_DIGEST=$(digest base)
W16_DIGEST=$(digest w16)
W17_DIGEST=$(digest w17)
export BASE_DIGEST W16_DIGEST W17_DIGEST
export W17_MODE=full W17_SMART=park W16_MODE=full W16_POLICY=linked W16_ROUND=1
out=dist/stability
mkdir -p "$out"
manifest="$out/clients.sha256"
( cd "$RFF_PACKAGES"; shasum -a 256 base w16 w17 ) >"$manifest"
for round in 1 2 3; do
  dir="$out/$round"
  mkdir "$dir"
  mkdir "$dir/volume"
  ln -s "$RFF_PACKAGES" "$dir/packages"
  case $round in
    1) tasks=(N1 A park) ;;
    2) tasks=(A park N1) ;;
    3) tasks=(park N1 A) ;;
  esac
  for route in "${tasks[@]}"; do
    echo "round $round $route"
    (cd "$RFF_PACKAGES"; shasum -a 256 -c "$OLDPWD/$manifest")
    if [[ $route == park ]]; then
      export W17_ROUND=$((1+(round-1)%2))
      bash lab/cluster.sh memory A w17client >"$dir/A-$W17_ROUND.log" 2>&1
      continue
    fi
    dest=$dir
    layout=memory
    export RFF_ARM_VOLUME=0
    if [[ $route == N1 ]]; then dest+=/volume; layout=single; RFF_ARM_VOLUME=1; fi
    W16_GROUP=guard bash lab/cluster.sh "$layout" "$route" w16 >"$dest/$route-guard.log" 2>&1
    W16_GROUP=safety RFF_PUT_HASH=early bash lab/cluster.sh "$layout" "$route" w16 >"$dest/$route-safety.log" 2>&1
  done
done
(cd "$RFF_PACKAGES"; shasum -a 256 -c "$OLDPWD/$manifest")
