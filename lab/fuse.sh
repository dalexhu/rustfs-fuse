#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker run --rm --device /dev/fuse --cap-add SYS_ADMIN \
  -v "$PWD:/source:ro" local/rff-m1:dev sh -ec '
    mkdir /tmp/build
    cd /tmp/build
    cp -r /source/Cargo.* /source/rust-toolchain.toml /source/src /source/tests /source/examples .
    cargo fmt --all -- --check
    cargo clippy --locked --all-targets -- -D warnings
    cargo test --locked --all-targets
    cargo build --locked --all-targets
    exec runuser -u tester -- timeout 30 python3 /source/lab/fuse.py "$PWD/target/debug/examples/probe"
  '
