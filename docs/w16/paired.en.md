# W16 · Parallel draft and intent sync

[中文](paired.zh-CN.md) · [Prior miss](data.en.md) · [Matched cells](paired-matched.md) · [Measurements](paired.md) · [Samples](paired.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52428473229) · [Open latency](direct.en.md)

**46 of 48 cells passed on 2026-12-29 UTC. Hold the optimization.** The previous A round 1 rewrite of a 1 MiB file moved from +21.72% to −45.92% against each run's alpha.2. The new observation was 173.36 ms vs 320.58 ms. Same-run data also passed (−30.72%). This result alone cannot establish a durable fix.

Two other A cells missed the 10% limit. Truncating a 1 MiB file to zero in round 2 took 313.90 ms vs 256.93 ms (+22.17%). Open consumed 287.54 ms at total rank 29. Rewriting 4 KiB in round 1 took 268.82 ms vs 198.07 ms (+35.72%). Draft sync consumed 208.77 ms at total rank 29. The matching data controls also exceeded the budget (+18.75% and +28.83%). N1 and proxy passed all cells.

The median paired change in p95 versus data was +11.97% for draft sync, +0.68% for fsync and +2.67% overall. Keep both barriers and investigate open and local storage stalls separately. All 4,752 saves including warmups passed correctness and traffic checks. All six safety cycles passed. All 30 matrix environments cleaned up. The comparison failed only the latency gate. Local replay matched the native table and uncompressed samples byte for byte.

[Initial dispatch](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427875595) showed zero jobs and rejected cancellation with HTTP 409. We selected the replacement run on the same commit before any samples were available. Only that run contributes data.

## Change and safety

The previous 1 MiB rewrite at total rank 29 spent 20.87 ms installing the intent and 38.70 ms in PUT. This experiment targets the local work before PUT. It does not change PUT or relax the directory sync. While FUSE serializes edits, read and hash the stable draft first. Then synchronize the draft and private Sending file concurrently. Wait for both operations and the remote guards before replacing Editing and flushing the directory. The extra blocking thread can cost more than it saves when storage is fast.

The paired policy is restricted to lab-timing, same-key existing objects and drafts with both sizes ≤1 MiB. It inherits the [retire recovery window](retire.en.md). An injected ENOSPC on draft sync left the active record intact and removed the temporary record. Linux ARM64 exercised safety and both rewrite sizes through FUSE. No physical power cut was tested.

The [x86_64 regression job](https://github.com/dalexhu/rustfs-fuse/actions/runs/52428473229/job/162182992354) ran on N1 using the timing binary with serial policy. The streaming scan deleted all 600 objects. A 64 MiB overwrite throttled to 5,000,000 bytes/s completed fsync in 14.21 seconds and matched the remote bytes. The conflicting namespace was rejected with the key identified. [Selected log lines](native-regression.txt) include cleanup. Release archive validation remains pending.

## Scope and reproduction

Each cell rotates published alpha.2, same-build data and paired. Discard three warmups per method. Compare the 29th of 30 open-through-close saves to 110% of the same cell's alpha.2 p95 using integer nanoseconds. Stage deltas use the concurrent data control. The historical control used other workers. This matrix excludes 64 MiB objects and D2. Repeat with suite paired. Remove --report-only to enforce the gate.

```bash
python3 -B lab/summarize_w16.py docs/w16/paired.jsonl.gz --paired --report-only \
  --run 52428473229 --commit 91f55b78c4077c2fc0dff822d1e48cdef8765954 | diff - docs/w16/paired.md
python3 -B lab/pipeline_check.py docs/w16/data.jsonl.gz docs/w16/paired.jsonl.gz --paired | diff - docs/w16/paired-matched.md
```
