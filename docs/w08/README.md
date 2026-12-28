# W08 · Cross-node S3 write preconditions

[简体中文](README.zh-CN.md) · [Plan](../v0.2.0-alpha.2.en.md) · [W07 layout](../w07/README.md) · [W09 FUSE tests](../w09/README.md)

## Results on 2026-12-28

The [standalone control](control.txt) passed 60 two-writer trials. The [D1 run](topology.txt) used four RustFS 1.1.0 processes on one Docker host, with one 16-drive erasure set on tmpfs. Each of the six node pairs passed 60 races. All 360 returned one 200 and one 412. No 409 responses occurred. The first 1,440 HEAD and 1,440 GET results agreed with the successful request. There were no retries at the SDK or gateway.

[Pair counts](summary.md) · [Local per-race data](races.jsonl) · [Hosted x86_64 repeat](https://github.com/dalexhu/rustfs-fuse/actions/runs/52390309651)

The sequential test covered conditional creation, duplicate creation, replacement, stale overwrite and a DELETE using the version from before another node's PUT. The stale DELETE returned 412 and preserved the new bytes. Deleting with the current ETag returned 204, followed by four 404s. Identical rewrites and a metadata-only change preserved the ETag. A matching ETag alone cannot distinguish those revisions.

## Method

The [S3-only probe](../../lab/w08.py) uses six unordered pairs, two conditions, three request pairings and ten rounds, swapping roles on alternate rounds. P means PutObject and M means CompleteMultipartUpload with one uploaded part. Each trial uses a fresh key and distinct payloads. Both workers wait at a barrier before the final request. They send If-None-Match for creation or the same initial If-Match for replacement. Failed multipart uploads are aborted. The winner is determined by the responses before comparing content.

Each JSON line records a run ID, case key, endpoint order, two responses (status, S3 error code, ETag), expected result, observations from A through D, elapsed milliseconds and verdict. Each observation contains HEAD and GET ETags, HEAD length, actual byte length and SHA-256. The checker reconstructs the winning bytes from the key and endpoint. It rejects a mixed run, missing trial, duplicate, wrong endpoint order, double success or stale first read. A 409 is allowed only alongside one 200 and matching reads.

## Repeat without FUSE

Use an isolated Docker host with the [W07 prerequisites](../w07/README.md), Python 3 and a Bash shell. The first command builds the Debian test image. The older standalone control also uses the local/rff-m1:dev image from lab/Dockerfile.

```bash
set -euo pipefail
docker build -t local/rff-w89:dev - < lab/Dockerfile.validation
docker build -t local/rff-m1:dev - < lab/Dockerfile
bash lab/s3.sh write-contract
out=$(mktemp -d)
RFF_TEST_IMAGE=local/rff-w89:dev bash lab/cluster.sh memory w08 >"$out/contract.log"
grep '^{"run":' "$out/contract.log" >"$out/races.jsonl"
python3 lab/summarize_w08.py "$out/races.jsonl"
```

To check the committed sample offline, run `python3 lab/summarize_w08.py docs/w08/races.jsonl | diff - docs/w08/summary.md`. These observations cover a healthy single-host cluster. They give no multi-host, outage or cross-key atomicity guarantee.
