#!/usr/bin/env bash
set -euo pipefail
out=${1:?new output directory required}
mkdir "$out"
out=$(cd "$out" && pwd)
cd "$(dirname "$0")/.."
export RFF_BIN_DIR="$out/bin"
mkdir "$RFF_BIN_DIR"
{
  date -u
  if ! docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester local/rff-m1:dev \
    sh -ec 'test -c /dev/fuse && test -w /dev/fuse && command -v fusermount3'; then
    echo "UNVERIFIED: check Docker, lab image, /dev/fuse and SYS_ADMIN" >&2
    exit 77
  fi
  trap 'echo "FAIL $stage"' ERR
  stage=fuse
  bash lab/fuse.sh
  echo "PASS $stage"
  for stage in sdk directory metadata coalesce reuse read faults; do
    bash lab/s3.sh "$stage"
    echo "PASS $stage"
  done
  date -u
} 2>&1 | tee "$out/report.log"
