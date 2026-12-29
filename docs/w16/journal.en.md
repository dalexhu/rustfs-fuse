# W16 · Local write journal

[中文](journal.zh-CN.md) · [Prior overlap test](phases.en.md) · [Paired table](journal.md) · [Journal breakdown](journal-stages.md) · [Samples](journal.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52411665907) · [Prepared intent and range reads](pipeline.en.md)

**Retain explicit file sync.** Across 72 cells, the median paired change with O_SYNC was −1.61% for journal p95 (39 lower), +0.34% for fsync p95 and +1.45% for total p95. Journal p50 rose 0.84%. Against published alpha.2, nine cells exceeded +10% (N1 one, direct A three, proxy five). The serial control exceeded it in eight cells. Only four failures overlapped. All 7,128 saves, six safety runs and 30 cleanups passed validation. The final performance gate failed as expected from the downloaded results. Recomputed tables and decompressed records matched the runner.

The last table in the breakdown shows actual phase times of the O_SYNC observation at total rank 29 whenever either mode exceeded the limit. The worst relative miss (+49.26%, proxy round 2, 4 KiB one-byte edit) spent 49.95 ms of 132.67 ms in the journal. The same case in round 1 spent 111.16 ms in write alone. Direct A's 4 KiB rewrite in round 1 spent 118.64 ms opening the file and only 1.80 ms in the journal. These outliers span several phases. Further work should separate temporary-file write, rename and directory sync and repeat on dedicated storage before changing durability behavior.

## What changed

The control writes a serialized record to a new private file and calls sync_all. The lab variant opens the file with O_SYNC and writes the serialized buffer using write_all. It saves the explicit file sync call. Synchronous I/O still has a cost. Both paths require exclusive creation with mode 0600, rename and directory sync. Draft synchronization, durable intent before remote mutation, acknowledgement and cleanup ordering remain in place. An existing temporary file fails closed. The default uses explicit file sync. Testing requires the lab-timing feature and RFF_SYNC_TRACE=journal.

Each cell rotates the published alpha.2 binary and two modes of the same lab binary. Both lab modes prepare the snapshot and remote checks serially. Each variant has three warmups and 30 observations per cell. The journal subtotal sums intent, acknowledgement and finish for each individual save, then takes percentiles. It includes cleanup and directory operations. It excludes draft synchronization and work before fsync. The summary shows medians across cells, including medians of paired percentage changes. The release comparison uses total p95 against alpha.2 independently in each cell.

Linux ARM64 local tests exercised temporary-file collisions, N1 truncation, conflict and crash recovery. Process termination does not test physical power loss. Reproduce a new run with the [W16 instructions](README.md). Remove --report-only to enforce the 10% limit.

```bash
python3 -B lab/summarize_w16.py docs/w16/journal.jsonl.gz --journal --report-only \
  --run 52411665907 --commit 5a4fc89817cd1a570ed5c2a88dfa94f0c83c6114 | diff - docs/w16/journal.md
python3 -B lab/write_diagnostics.py journal docs/w16/journal.jsonl.gz | diff - docs/w16/journal-stages.md
```
