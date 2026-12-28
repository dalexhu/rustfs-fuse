#!/usr/bin/env bash
# Run on Linux with the pinned Rust toolchain and Python >=3.11.
set -euo pipefail
cd "$(dirname "$0")/.."
commit=$(git rev-parse --verify "${1:?commit required}^{commit}")
out=$PWD/dist/v0.1.0
mkdir -p dist
if [[ -e "$out" ]]; then
  echo "Existing candidate at $out, choose a fresh checkout" >&2
  exit 1
fi
src=$(mktemp -d)
trap 'rm -rf -- "$src"' EXIT
git archive "$commit" | tar -xf - -C "$src"
cd "$src"
python3 lab/package.py "$commit" "$src/candidate"
cd candidate
sha256sum -c SHA256SUMS
mv "$src/candidate" "$out"
