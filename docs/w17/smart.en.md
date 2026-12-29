# W17 · Selecting a commit path

[中文](smart.zh-CN.md) · [Adaptive scheduling](adaptive.en.md) · [Server cost](../server/README.md) · [Results](smart.md) · [Samples](smart.jsonl) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52412177954) · [Compact ranges](compact.en.md)

**Periodic probes hurt tail latency.** The first run selected copy for 28 of 30 measured N1 edits per round and two of 30 on each D1 route. In all six cells the p95 observation was a forced switch on save 16 or 32. A round 1 (+15.01%) and proxy round 2 (+17.93%) exceeded the 10% budget against PUT. Native jobs checked correctness. The offline gate returned 2.

[Revised run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52413355103) · [Rolling medians](rolling.md) · [Samples](rolling.jsonl)

**Rolling medians passed all six latency checks. Keep the policy experimental.** Both runs independently verified 648 saves each, including calibration, with exact decision replay, full readback and no pending uploads. The revised version chose copy for all 60 measured single-node saves. Upload fell from 64 to 8 MiB per edit and p95 fell 10.64% and 22.98% versus PUT. Its p95 still exceeded fixed copy by 18.82% and 3.78%. On D1 all 120 measured saves chose PUT. The p95 changes were +1.41% and −0.25% on A, −7.50% and +2.86% through the proxy. **D1 gained no upload reduction.** With calibration included, average smart upload was 12.67 MiB on N1 and 59.33 MiB on D1. The two runs used different runners. Compare against controls inside each round, not absolute times across runs.

## Decision rule

Only the lab-multipart build on the isolated loopback endpoint with RUSTFS_FUSE_LAB_COPY=w17-smart participates. Existing same-key, equal-size and conditional write guards apply. Objects below 32 MiB or with over 25% of bytes in dirty parts use conditional PUT. Count actual tail length. For each mount, part count and dirty part count, alternate PUT and fixed four-way multipart on the first six eligible saves. Retain the last five acknowledged durations per path from selection through durable acknowledgement. Choose copy only when its upper median is more than 5% faster. The first version reversed that choice every 16th eligible commit. The revision compares rolling medians on every save without forced switching. It can react when the active path slows, but cannot detect a speedup of the idle path in isolation. These are experimental thresholds.

One real edit takes one path. An error never triggers a second replacement. Linux ARM64 tests exercised conflict and lost completion after priming the same descriptor with PUT. They verified the exported draft, remote bytes, retained journal and absence of pending uploads. Local tests also cover small objects, a write crossing a part boundary, resizing and repeated clean fsync.

## What the benchmark measures

Three mounts of the same binary write distinct 64 MiB keys. Each keeps a descriptor open. The clock starts at the one-byte write and stops after fsync. Opening, the first full download, readback and close are outside the interval. Each round rotates all six execution orders and changes the touched part. Each variant has six calibration saves and 30 measured saves. The checker reconstructs decisions from timing history and checks the observed 4 or 15 requests, upload, copy and download counts. p95 is observation 29 of 30. The reference is forced PUT with the same build. No comparison to alpha.2 open-to-close latency is implied.

This experiment cannot satisfy the full W17 release criteria on its own. Calibration PUTs cost 64 MiB each, the first download remains, and the policy has no signal for cluster CPU. A mount that sees few eligible saves may never leave calibration. Run native.yml with suite=smart to repeat. Add --require-budget to check the 10% latency limit.

```bash
python3 -B lab/commit_cost.py smart docs/w17/smart.jsonl --periodic --run 52412177954 \
  --commit af7dc64a2f796057af8e3a979a89be2278008d9d | diff - docs/w17/smart.md
python3 -B lab/commit_cost.py smart docs/w17/rolling.jsonl --run 52413355103 \
  --commit 578eed598105c01492d958cfe82ae504946debf2 | diff - docs/w17/rolling.md
```
