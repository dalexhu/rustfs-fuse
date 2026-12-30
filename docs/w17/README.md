# W17 · Conditional multipart copy for an in-place edit

[简体中文](README.zh-CN.md) · [Plan](../v0.2.0-alpha.3.en.md) · [FUSE baseline](../w15/README.md) · [S3 preconditions](../w08/README.md) · [FUSE experiment](client.en.md) · [Commit selection](smart.en.md) · [Compact ranges](compact.en.md) · [Batch checkpoints](wave.en.md) · [First edit](dsync.en.md) · [Repeated trials](stability.en.md) · [Complete edits](cycle.en.md) · [Larger reads and orphan cleanup](bulk.en.md) · [ARM64 · Direct commits and network cost](arm.en.md)

The question was whether RustFS 1.1.0 can rebuild the same key from seven conditional range copies and one uploaded part without accepting a stale source or replacing a newer object. This report covers an isolated S3 experiment. It does not establish Rust client recovery, FUSE save latency, physical disk cost or multi-host safety.

## Decision

**Keep multipart disabled outside the lab. On D1, copy p95 rose 32.27% and 30.44%, exceeding the 10% limit in both rounds.** [Two native rounds](https://github.com/dalexhu/rustfs-fuse/actions/runs/52400664124) ran on one hosted Linux x86_64 VM on 2026-12-28 UTC. Across four fresh deployments all 56 races produced one HTTP 200 and one 412. All 56 fault cases preserved the expected object and draft. The 240 timed samples and 24 warmups passed byte verification. No incomplete upload remained at the end of any run.

| Round | Lab | PUT p95 ms | Copy p95 ms | Δ |
| ---: | --- | ---: | ---: | ---: |
| 1 | N1 | 538.89 | 432.69 | -19.71% |
| 1 | D1 | 768.92 | 1017.03 | +32.27% |
| 2 | N1 | 542.41 | 438.54 | -19.15% |
| 2 | D1 | 720.25 | 939.47 | +30.44% |

[Round 1](native-1.md) · [Data](native-1.jsonl) · [Round 2](native-2.md) · [Data](native-2.jsonl) · [Environment](host.txt)

[Local rehearsal](local.md) and [data](local.jsonl) used emulated amd64 userspace on ARM64 alongside other workloads. D1 copy p95 rose 13.90% in that rehearsal. Local timings are excluded from the native table. The [first hosted launch](https://github.com/dalexhu/rustfs-fuse/actions/runs/52400457127) ended before the probe because the worker could not read the private host directory. The corrected launcher mounts only a readable subdirectory containing the public helpers.

## What the worker verifies

- The [launcher](../../lab/w17.sh) adapts a private copy of [cluster.sh](../../lab/cluster.sh). Every invocation creates a new isolated bucket, test user and network. Only helper sources are mounted read-only in the non-root worker. The user has W08 permissions plus ListBucketMultipartUploads for independent cleanup checks. AbortMultipartUpload is needed for unfinished uploads. The launcher never accepts an existing S3 endpoint or bucket.
- The [probe](../../lab/w17.py) operates on disposable, unversioned, plain objects. N1 is standalone. D1 runs A–D on one host in one 16-drive tmpfs erasure set with standard parity 4. Each D1 client uses a fixed backend through a loopback gateway. The gateway never retries. No multi-host D2 resources were used.
- The stale-source case replaces the first byte after initiation. The range copy must fail with 412. The stale-target case replaces the object after copying and uploading but before completion. Conditional completion must fail with 412. An incorrect part ETag must yield 400 InvalidPart. A valid three-part upload replaces the middle 8 MiB and copies a four-byte tail. Verify the first HEAD and GET on every node, compare every byte and delete only the verified object with its ETag.
- In a race, M first copies 8 MiB from the same key, then uploads a four-byte edit. P is a direct conditional PUT. Both contenders wait at a barrier before completion or PUT using the same base ETag. Run MP and MM twice on N1 and in both directions for all six node pairs on D1. Require one 200 and one 412 or 409. The first HEAD and GET from all nodes must agree with the winner. ETags are opaque conditions. [W08](../w08/README.md) shows why unchanged ETags cannot establish metadata stability.
- The [fault relay](../../lab/w17_faults.py) uses a private directory containing a full draft and a test-only intent with upload ID and part tags. It injects an external update, drops the reply after forwarding the operation, or kills only the child SDK process after receiving the backend reply. It exercises copy, upload, completion and abort separately. Two extra cases substitute a synthetic HTTP 200 XML Error body for copy and completion without forwarding. The SDK must detect the error. These injected bodies are not observations of RustFS returning malformed results.
- Require one attempt, unchanged draft and intent, and a verified remote state in all 14 cases per layout. An external update does not prevent staging a dirty part or aborting an upload. Those operations must leave the external bytes intact. Losing the completion response or process can leave the new version committed. Reconcile by independent reads, without replay or fallback PUT. Abort only a known outstanding ID owned by that run. Refuse truncated listings, check for pending uploads and verify labelled resource cleanup. This isolated relay tests one SDK call at a time, without simulating a machine power failure or exercising a production recovery journal.

## Benchmark boundaries

Each method fetches 64 MiB from a single conditional GET into memory, toggles one byte and commits conditionally. The edit rotates through eight 8 MiB parts. Two successive edits use the same position to restore the original bytes and alternate which method goes first. The second edit uses the returned ETag. After each save a separate GET checks every byte, via D in D1. After the final pair every node is checked again. A successful copy path must send one dirty part and seven source ranges. Calls, PUT lengths and copy ranges come from SDK before-send events. Download bytes are measured from the GET result. Exclude headers, XML and independent verification.

| Method | Download | Upload | Copy ranges | Client object payload | Requests |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full conditional PUT | 64 MiB | 64 MiB | 0 | 128 MiB | 2 |
| Conditional multipart | 64 MiB | 8 MiB | 56 MiB | 72 MiB | 11 |

Upload payload falls 87.5% and total client object payload falls 43.75%. The nine additional requests matter for latency. A copy range is a logical byte count. It cannot quantify disk writes or erasure coding costs. Timings cover the first GET through the PUT or completion response, excluding setup, verification and cleanup. Each layout and method uses three warmups and 30 measurements. p50 is the median and p95 the 29th sorted observation. Compare only the paired methods within the same run. The [W15](../w15/README.md) FUSE path uses smaller range reads and includes local staging.

## Reproduction

On a disposable local Docker host with the [W07 prerequisites](../w07/README.md), Python 3.11+ and amd64 container support, verify the Docker context first. Keep raw logs private. No FUSE device is required by this experiment.

```bash
set -euo pipefail
umask 077
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w17-run.XXXXXXXX")
docker build --platform linux/amd64 -t local/rff-w89:dev - <lab/Dockerfile.validation
for route in N1 D1; do
  bash lab/w17.sh "$route" >"$work/$route.log"
done
python3 -B lab/w17_check.py "$work" --pack "$work/evidence.jsonl"
python3 -B lab/w17_check.py "$work/evidence.jsonl" --require-budget
```

The final command additionally fails if copy p95 exceeds the control by more than 10% on either layout. Passing this S3 screen alone cannot enable the client path. Use this offline check to recompute recorded summaries and exercise rejection cases.

```bash
set -euo pipefail
for stem in local native-1 native-2; do
  python3 -B lab/w17_check.py "docs/w17/$stem.jsonl" | diff - "docs/w17/$stem.md"
done
python3 -B lab/w17_test.py -v
```

[Local PUT and repeated edit trials](../arm-transfer/README.md)

[Local sync and storage trials](../arm-lean/README.md)

[Three local stability rounds](../arm-stability/README.md) · [Release assessment](../arm-stability/release.md)
