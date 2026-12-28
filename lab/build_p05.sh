#!/usr/bin/env bash
# Build from two pinned revisions and the current P04 source. Isolate Cargo outputs.
set -euo pipefail
out=${1:?new output directory required}
mkdir "$out"
out=$(cd "$out" && pwd)
cd "$(dirname "$0")/.."
test "$(git rev-parse 'v0.1.0^{commit}')" = 45829ac3283d88f3018817dd213bd511a8876a25
src=$(mktemp -d)
trap 'rm -rf -- "$src"' EXIT
mkdir "$src/base" "$src/p03" "$src/p04"
git archive v0.1.0 | tar xf - -C "$src/base"
git archive 33c148e960eeb5a5f616d37bf1138c941819cc2a | tar xf - -C "$src/p03"
cp -R Cargo.toml Cargo.lock rust-toolchain.toml src "$src/p04/"
docker run --rm -v "$src:/source:ro" -v "$out:/out" local/rff-m1:dev sh -ec '
  for variant in base p03 p04; do
    cd "/source/$variant"
    export CARGO_TARGET_DIR="/tmp/target-$variant"
    cargo build --release --locked --bin rustfs-fuse
    cp "$CARGO_TARGET_DIR/release/rustfs-fuse" "/out/$variant"
  done
  cd /out
  sha256sum base p03 p04 > SHA256SUMS
  sha256sum -c SHA256SUMS
'
