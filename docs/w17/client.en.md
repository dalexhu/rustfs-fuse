# W17 · In-place writes through FUSE

[中文](client.zh-CN.md) · [Independent S3 probes](README.md) · [Both rounds](client.md) · [Samples](client.jsonl) · [Parallel copy](parallel.en.md)

## Decision

**The 10% latency gate failed. Keep multipart copy disabled in regular builds.** On 2026-12-28 UTC all six environments passed behavior and cleanup checks. The 396 byte comparisons included 36 warmups and 360 timed saves. Total p95 fell 4.37% and 6.01% on N1, rose 36.84% and 26.17% on A, and rose 29.94% and 46.71% on proxy. All four cluster runs also showed higher fsync p95. Both the FUSE and S3 experiments failed the cluster budget. Multi-host D2 was outside this test. Lab binary SHA-256 `74d35dd9e833b1423274e82f90f586f5f84ec7b7459cb6257194db71fb8bc4a7`.

## Measurement

[Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52400961642) built commit `5aa3fe45ddb253610be7e42aa94bd39ee9efeaa7` once and verified its digest on each worker. Each route alternated the published alpha.2 and the experimental binary on the same Linux x86_64 runner. N1 used a single node. A and proxy used a pinned node and a load balancer on single-host four-node clusters. Each round used a fresh environment with three warmups and 30 measurements per method. Each pair of time columns shows the median and the 29th ordered observation. Total time spans open through close, including one pwrite and fsync. Object setup, mounting, independent byte comparison and checks for pending uploads were outside the timer.

Each save changed one byte in a 64 MiB object, rotating across eight parts. Both methods downloaded 64 MiB. Uploading 8 MiB and copying seven ranges totaling 56 MiB cut upload by 87.5% and client payload by 43.75%, from 128 to 72 MiB. HTTP requests including open, checks and save rose from 70 to 81. The independent S3 probes only count GET and commit operations. Logical copy ranges provide no estimate of physical disk writes or erasure coding costs.

## Scope and recovery

- The lab requires `--features lab-multipart`, `RUSTFS_FUSE_LAB_COPY=w17`, an isolated `http://127.0.0.1:9080` endpoint, an `rff-` bucket and a simple key. Use only with a probed test backend. An existing object must retain its size and contain both clean and dirty parts. Resizes, fully dirty objects and other ineligible cases use the original conditional PUT before multipart initiation.
- The original ETag guards each source copy and final completion. Object attributes and tags are checked again. An early local test exposed an incompatible content type on the next edit when initiation omitted it. The client now specifies `application/octet-stream`. Mounted tests cover successive edits, clean sync, a short tail, boundary crossing and resize fallback.
- A full local draft accompanies a version 2 journal with phase, dirty mask, upload ID and part ETags. Older clients reject the record. Use the same lab build for offline export. A confirmed conflict returns ESTALE and aborts the owned upload. A lost completion response returns EIO and retains the journal and draft for independent readback without replay or PUT fallback. A lost initiation response may leave an unknown upload ID. Never guess ownership for cleanup. The independent probes interrupt SDK processes at individual stages. Recovery equivalence across all mounted client crash windows remains unproven.

## Reproduction

Omit `--report-only` to enforce each round's p95 limit. The workflow requires a test ref containing the lab and provisions isolated clusters.

```sh
python3 -B lab/w17_client_test.py
python3 -B lab/w17_client_check.py docs/w17/client.jsonl --report-only | diff - docs/w17/client.md
gh workflow run native.yml --ref "$TEST_REF" -f suite=w17client
gh run watch "$RUN_ID"
work=$(mktemp -d)
gh run download "$RUN_ID" -D "$work/raw"
python3 -B lab/w17_client_check.py "$work/raw" --adaptive --feedback 2 --run "$RUN_ID" --commit "$TEST_SHA" --pack "$work/client.jsonl"
```
