# W16 · Truncating saves on Linux FUSE

[简体中文](README.zh-CN.md) · [Alpha.3 plan](../v0.2.0-alpha.3.en.md) · [W15 baseline](../w15/README.md) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52400388265) · [Concurrent checks](guards.en.md) · [Local journal](journal.en.md) · [Prepared intent and range reads](pipeline.en.md) · [Confirmation cleanup](retire.en.md) · [Draft sync](data.en.md) · [Parallel sync](paired.en.md) · [Open latency](direct.en.md) · [First write, directory sync and PUT](barrier.en.md) · [ARM64 · First journal and directory sync](arm.en.md)

**The performance gate failed on 2026-12-28 UTC.** All 15 native jobs completed and all 30 environments confirmed cleanup. Correctness and traffic checks passed. The independent post-run check found **7 of 72** route, operation, size and round combinations above the 10% latency budget. The workflow tested the workload only. Its green status alone does not qualify this change for release.

The first attempt used test commit `f59c331fabfd5e47f5dfe05db8e4aa90627b1e2f` and x86_64 executable SHA-256 `bad09c512aee67bff868b0159b4fb7578266890aff94ef6a446107282af7f443`. The comparison used the [published alpha.2 archive](../v0.2.0-alpha.2-release.en.md). Across 2,376 pairs the runner checked 4,752 complete objects, including 432 warmup samples and 4,320 measured samples. All six safety rounds passed. Proxy jobs observed two to four successful PUT backends.

Every qualifying truncating save transferred zero old object bytes and uploaded exactly the new length. Replacing 64 MiB with 4 KiB reduced requests from 70 to 7 and client payload amplification from 16,385 to 1. In this case p95 fell by 90.46–96.20% across all routes and rounds. The one-byte control retained the original request count and whole-object traffic.

## Cases over budget

| Route | Operation | Round | Bytes | Base p95 ms | W16 p95 ms | Change % | ≤ 10% |
|---|---|---|---|---|---|---|---|
| A | byte | 1 | 4096 | 35.621293 | 40.099247 | +12.57 | FAIL |
| A | byte | 2 | 4096 | 33.589113 | 38.084136 | +13.38 | FAIL |
| N1 | rewrite | 2 | 1048576 | 28.425784 | 41.703505 | +46.71 | FAIL |
| proxy | byte | 2 | 1048576 | 55.139208 | 69.712470 | +26.43 | FAIL |
| proxy | rewrite | 1 | 4096 | 221.239272 | 252.989098 | +14.35 | FAIL |
| proxy | rewrite | 1 | 1048576 | 178.079675 | 220.066380 | +23.58 | FAIL |
| proxy | rewrite | 2 | 4096 | 108.366981 | 139.761386 | +28.97 | FAIL |

Four breaches were complete rewrites. Three were in-place controls where the new staging path does not run. Both rounds exceeded the limit for the 4 KiB direct A control and the 4 KiB proxy rewrite. The cause remains unresolved. For example, on the second 1 MiB N1 rewrite the median declined from 26.08 to 21.23 ms while fsync p95 rose from 17.64 to 31.33 ms. Investigate the open and fsync tails using controlled hosts, then repeat the complete paired check before release.

## What changed

For an existing nonempty plain object, the first writable O_TRUNC open can start with an empty private staging file. The [workspace](../../src/writeback/mod.rs) preserves the initial ETag, original length and quota checks. It excludes other open descriptors, existing staged data, failed or dirty state and unlinked objects. A failed journal write does not install an empty file. The original content never needs to be overwritten merely to open the file.

The [S3 client](../../src/s3.rs) still checks HEAD and tags. It also requests byte zero with If-None-Match set to the original ETag. Only HTTP 304 allows the client to skip staging the old content. A successful response with data falls back to conditional staging. An authorization error stops the open. The final save rechecks metadata and uses a conditional PUT of the entire new object. The optimization does not change random writes, rename atomicity, single-writer limits or the 64 MiB ceiling.

## Test scope

[The paired driver](../../lab/w16.py) exercises four workloads. Empty, short and rewrite open with O_TRUNC and then write zero bytes, 4 KiB or the full initial length. Byte replaces one byte in place at offset (42 + 7919 × repetition) modulo file length. Each trial seeds an object before mounting, measures open through close, compares complete content independently after close and removes the disposable object. Verification, mount, unmount and cleanup are outside the timed interval.

N1 is standalone RustFS 1.1.0. A and proxy are D1 with four processes in a single VM using 16 tmpfs drives in one erasure set. The fixed route uses A. The proxy rotates requests. D1 setup writes through B and verifies through C. Physical multi-host D2 remains untested.

Each route and workload has a dedicated GitHub-hosted Linux x86_64 job. Each job runs two fresh environments. In every size and round the published alpha.2 binary and the W16 release-mode test build execute in pairs on that VM. The leading variant alternates on each repetition and reverses in the second round. The W16 test binary still identifies as alpha.2. Its digest and test commit identify this experiment. No release package was produced.

The separate safety workload tests a proxy rejecting range GET while HEAD succeeds, visibility through an existing descriptor, an empty commit, concurrent deletion and replacement, quota exhaustion, metadata changes and killing the mount process before sync. The latter checks that the original survives and the draft can be exported offline. A process kill does not simulate loss of host power or storage. The proxy case verifies error handling at the client boundary. It does not establish equivalent policy behavior on every S3 implementation.

## Reading the data

[Paired results](summary.md) · [Sanitized trials](raw.jsonl.gz) · [Checker](../../lab/summarize_w16.py)

- Each size has three warmup pairs and 30 measured pairs per round. The nearest-rank p95 is the 29th sorted open-through-close time. Compare each variant's p95 in the same cell using unrounded nanoseconds. Report every increase greater than 10% separately. Never pool routes, rounds or sizes to override a breach.
- L is the number of bytes written by the application, D and U count object bytes downloaded and uploaded by the mount. The control byte workload has L=1. For L=0, ratios are undefined. Neither variant uses server-side copy. Request totals include HEAD, tags, LIST and the conditional GET. HTTP byte counts include protocol overhead. Independent verification uses a separate endpoint.
- Phase columns report medians and p95 in ms. HTTP bytes are medians. Peak staging allocation is sampled every 2 ms and can miss brief peaks. RSS is the maximum process high-water mark. Worker jobs may run on different hardware. Compare only the two variants within a job.

## Reproduction

From the repository root with Python 3.11+, verify all measurements and regenerate the historical report. The report-only flag preserves p95 failures in the table while still refusing malformed or incomplete evidence.

```bash
set -euo pipefail
python3 -B lab/w16_test.py
python3 -B lab/summarize_w16.py docs/w16/raw.jsonl.gz --report-only \
  --run 52400388265 --commit f59c331fabfd5e47f5dfe05db8e4aa90627b1e2f | diff - docs/w16/summary.md
```

To run the full native matrix, use a ref containing the W16 workflow, set TEST_REF, and set RUN_ID to the returned workflow run ID. Use the script without --report-only for the performance gate. Exit 2 means the p95 gate failed after data validation. The raw directory must contain all 15 job artifacts and w16-binary. Keep the original logs private.

```bash
set -euo pipefail
gh workflow run native.yml --ref "$TEST_REF" -f suite=w16
gh run watch "$RUN_ID"
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w16.XXXXXXXX")
gh run download "$RUN_ID" -D "$work/raw" \
  --pattern 'N1-*' --pattern 'A-*' --pattern 'proxy-*' --pattern 'w16-binary'
sha=$(gh run view "$RUN_ID" --json headSha --jq .headSha)
python3 -B lab/summarize_w16.py "$work/raw" --pipeline --run "$RUN_ID" --commit "$sha" \
  --pack "$work/raw.jsonl.gz" >"$work/summary.md"
```

[Local PUT and repeated edit trials](../arm-transfer/README.md)

[Local sync and storage trials](../arm-lean/README.md)

[Three local stability rounds](../arm-stability/README.md) · [Release assessment](../arm-stability/release.md)
