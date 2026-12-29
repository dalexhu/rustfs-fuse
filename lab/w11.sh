#!/usr/bin/env bash
# Run one lane twice on a disposable hosted Linux VM.
set -euo pipefail
cd "$(dirname "$0")/.."
lane=${1:?writes, faults, bench or regression}
case $lane in writes|faults|bench|regression) ;; *) exit 2 ;; esac
[[ ${W11_SHA256:?} =~ ^[0-9a-f]{64}$ ]]
[[ ${GITHUB_SHA:?} == "$(git rev-parse HEAD)" ]]
out=$PWD/dist/$lane
mkdir "$out"
bash lab/native.sh --host-only | tee "$out/host.txt"
sed -n '/^image=/p' lab/s3.sh >>"$out/host.txt"
sed -n '/^proxy=/p' lab/cluster.sh >>"$out/host.txt"
docker image inspect local/rff-w89:dev --format '{{.Architecture}} {{.Id}}' >>"$out/host.txt"
mc --version >>"$out/host.txt"
W11_VERSION=$(python3 -B lab/version.py)
export W11_VERSION
base=rustfs-fuse-v$W11_VERSION-linux-x86_64
for round in 1 2; do
  dest="$out/$round"
  mkdir "$dest"
  (
    cd dist/packages
    echo "$W11_SHA256  $base.tar.gz" | sha256sum -c -
    test "$(cat SHA256SUMS)" = "$W11_SHA256  $base.tar.gz"
    tar xOf "$base.tar.gz" "$base/BUILDINFO" >"$dest/BUILDINFO"
    grep -Fx "commit=$GITHUB_SHA" "$dest/BUILDINFO"
    grep -Fx "version=$W11_VERSION" "$dest/BUILDINFO"
    grep -Fx 'target=x86_64-unknown-linux-gnu' "$dest/BUILDINFO"
  )
  start=$SECONDS
  if [[ $lane == writes ]]; then
    bash lab/validate_writes.sh
    mv dist/write-tests.* "$dest/results"
  else
    bash lab/w10.sh "$lane"
    mv dist/w10.* "$dest/results"
  fi
  echo "$GITHUB_RUN_ID $GITHUB_RUN_ATTEMPT $lane $round $GITHUB_SHA $W11_SHA256 $((SECONDS-start))" >"$dest/pass.txt"
done
