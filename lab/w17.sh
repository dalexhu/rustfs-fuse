#!/usr/bin/env bash
# Reuse cluster.sh's ephemeral bucket, role, labelled resources and mandatory cleanup.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export W17_MODE=${2:-all}
server=${3:-}
case "$W17_MODE" in all|probe|bench) ;; *) exit 2 ;; esac
case ${1:-} in N1) layout=single ;; D1) layout=memory ;; *) echo "usage: bash lab/w17.sh N1|D1" >&2; exit 2 ;; esac
test -z "${DOCKER_HOST:-}"
[[ "$(docker context inspect --format '{{.Endpoints.docker.Host}}')" == unix://* ]]
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w17.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
# Only public helper source is mounted. The host and container UIDs can differ.
mkdir "$work/worker"
cp lab/{write_contract.py,lab_routes.py,w17.py,w17_faults.py,server_load.py} "$work/worker/"
chmod 755 "$work/worker"
chmod 644 "$work/worker/"*.py
sed -n '/^image=/p' lab/s3.sh >"$work/s3.sh"
# Adapt only the copied launcher. Do not change the privileges of W08 or reuse FUSE.
python3 - "$work/cluster.sh" <<'PY'
import os
from pathlib import Path
import sys

s = Path("lab/cluster.sh").read_text()
s = s[:s.index('if [[ ${2:-} == w08 ]]; then')]
for old, new in [
    ('== single && ${2:-} == N1', '== single && ${2:-} == w08'),
    ('"s3:ListBucket",', '"s3:ListBucket","s3:ListBucketMultipartUploads",'),
]:
    if s.count(old) != 1:
        sys.exit("Unexpected lab launcher")
    s = s.replace(old, new)
if os.getenv("SERVER_SWEEP") == "1":
    flags = ("-e RUSTFS_OBS_GET_STAGE_LOCAL_SUMMARY_ENABLED=true "
             "-e RUSTFS_OBS_GET_STAGE_LOCAL_SUMMARY_SAMPLE_RATE=1 "
             "-e RUSTFS_OBS_GET_STAGE_LOCAL_SUMMARY_INTERVAL_SECS=1 "
             "-e RUSTFS_OBS_GET_STAGE_LOCAL_SUMMARY_FILE=/tmp/rff-stages.log "
             "-e RUSTFS_OBS_PUT_STAGE_METRICS_ENABLED=true ")
    assert s.count("-e RUSTFS_ACCESS_KEY ") == 2
    s = s.replace("-e RUSTFS_ACCESS_KEY ", flags+"-e RUSTFS_ACCESS_KEY ")
Path(sys.argv[1]).write_text(s)
PY
cat >>"$work/cluster.sh" <<'SH'
layout=single
if [[ $1 == memory ]]; then layout=D1; fi
worker=w17.py
prefix=()
if [[ -n ${SERVER_ROUTE:-} ]]; then
  worker=server_load.py
  prefix=(python3 -Bu "$SERVER_HOST" "$run" "$SERVER_ROUTE" "$gateway" "$SERVER_MODE" "$SERVER_ROUND")
fi
"${prefix[@]}" docker run --rm -i --platform linux/amd64 --label "$label" --network "container:$gateway" \
  -v "$PWD/worker:/lab:ro" -e W17_MODE -e SERVER_SWEEP -e SERVER_MODE -e SERVER_ROUND -e SERVER_ROUTE -e RFF_LAYOUT="$layout" -e BUCKET -e READER -e READER_SECRET \
  -u tester local/rff-w89:dev timeout 1500 python3 -Bu /lab/"$worker"
SH
unset SERVER_ROUTE SERVER_HOST
if [[ -n $server ]]; then
  case "$1:$server" in N1:N1|D1:A|D1:proxy) ;; *) exit 2;; esac
  export SERVER_ROUTE="$server" SERVER_MODE=${SERVER_MODE:-smoke} SERVER_ROUND=${SERVER_ROUND:-1}
  export SERVER_HOST="$PWD/lab/server_host.py"
fi
bash "$work/cluster.sh" "$layout" w08
