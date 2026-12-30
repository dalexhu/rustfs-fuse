#!/usr/bin/env bash
# Build all three Linux ARM64 clients with the same toolchain.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
mkdir -p dist/arm/packages
base=$(mktemp -d "$PWD/dist/arm-base.XXXXXX")
trap 'rm -rf "$base"' EXIT
ref=30bebb54e0ae188b77b3abebb7b5731e68eff901
test "$(git rev-parse 'v0.2.0-alpha.2^{commit}')" = "$ref"
git archive "$ref" | tar -x -C "$base"
# Only the local timing feature adds a direct edge to an already locked crate.
sed '/^name = "rustfs-fuse"$/,/^]$/ { /^ "aws-smithy-types",$/d; }' Cargo.lock | cmp - "$base/Cargo.lock"
cargo fetch --locked --target aarch64-unknown-linux-gnu
docker run --rm -u 0 -v "$PWD:/source" -v "$base:/baseline:ro" \
  -v "$HOME/.cargo/registry:/usr/local/cargo/registry:ro" \
  -w /source -e CARGO_TARGET_DIR=/target -e CARGO_NET_OFFLINE=true local/rff-editor:dev sh -ec '
    test "$(uname -m)" = aarch64
    cargo build --release --locked --manifest-path /baseline/Cargo.toml
    cp /target/release/rustfs-fuse dist/arm/packages/base
    cargo build --release --locked --features lab-timing
    cp /target/release/rustfs-fuse dist/arm/packages/w16
    cargo build --release --locked --features lab-multipart
    cp /target/release/rustfs-fuse dist/arm/packages/w17
  '
