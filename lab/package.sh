#!/usr/bin/env bash
# Local candidates can use an explicit tree. Public releases require an exact commit.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ${1:-} == --tree ]]; then
  rev=$(git rev-parse --verify "${2:?source tree required}^{tree}")
  provenance=tree:$rev
else
  rev=$(git rev-parse --verify "${1:?source commit required}^{commit}")
  provenance=$rev
fi
version=$(git show "$rev:Cargo.toml" | python3 -c 'import sys,tomllib;print(tomllib.loads(sys.stdin.read())["package"]["version"])')
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9.]+)?$ ]]
out=$PWD/dist/v$version
mkdir -p dist
if [[ -e "$out" ]]; then
  echo "Existing candidate at $out, choose a fresh checkout" >&2
  exit 1
fi
src=$(mktemp -d)
trap 'rm -rf -- "$src"' EXIT
git archive "$rev" | tar -xf - -C "$src"
cd "$src"
python3 lab/package.py "$provenance" "$src/candidate"
cd candidate
sha256sum -c SHA256SUMS
mv "$src/candidate" "$out"
