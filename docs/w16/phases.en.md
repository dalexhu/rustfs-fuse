# W16 · Where fsync spends time

[中文](phases.zh-CN.md) · [Prior checks](guards.en.md) · [Stage times](phases.md) · [Paired changes and tail counts](tails.md) · [Samples](phases.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52407726618) · [Local journal](journal.en.md)

**Keep overlap in the timing lab.** It lowered typical fsync latency in 44 of the 60 eligible comparisons. The median change across those cells was −1.04% for fsync p50 and −1.37% for total p50 versus serial preparation. The median p95 changes were −1.17% for preparation, +4.85% for fsync and +5.43% for total. The small gain in typical latency did not extend to the tail.

The live gate failed on six of 72 cells versus alpha.2, all on N1. Five used overlap. One 64 MiB output violated the limit even though both instrumented paths prepared it sequentially. This variation limits causal claims. All 7,128 saves (6,480 measured and 648 warmups) passed content, request and byte checks. All six safety runs and 30 cleanups passed.

For outputs up to 1 MiB, PUT was the largest interval in 33 of 40 pinned D1 tail samples and all 40 proxy tail samples. On N1, journal intent, acknowledgment or cleanup dominated 21 of 40 tail samples, PUT dominated 15, and preparation dominated four. The most promising next measurements are server-side PUT timing on D1 and local journal sync on N1. No durability barrier was removed.

The final local code restricts overlap to builds with `lab-timing`. The default build keeps the prior order, including hashing after validation, and skips clock sampling. This packaging decision was tested locally after the native experiment. With the feature enabled, `RFF_SYNC_TRACE=serial` selects the control and `RFF_SYNC_TRACE=overlap` selects the candidate and emits its trace.

## What the experiment measures

Test commit `0f02d557d5266319cb3edc518a1f27647a6fb2e9` builds one Linux x86_64 executable with `lab-timing`. Each comparison uses the published alpha.2 archive, a serial preparation control, and an overlap candidate. The control and candidate use the same executable and differ only in the preparation schedule. Both hash the exact local snapshot before recording the send intent. In the earlier build, hashing happened after the remote checks. Serial denotes the instrumented control in this run.

The candidate overlaps a blocking local snapshot with read-only S3 checks for same-key saves of at most 1 MiB **after editing**. A large object truncated to zero qualifies. A 64 MiB one-byte edit does not. Large outputs and rename keep local preparation and remote checks sequential. The mount serializes edits. The snapshot uses a cloned file descriptor. Both branches drain before publication, with a local failure taking precedence. A short-read test also rejects a simultaneous stale HEAD without publishing a prefix. The send journal, conditional PUT, confirmation journal and cleanup remain ordered. The metadata and prefix checks still require an isolated writer.

| Field | Timed interval |
|---|---|
| sync | Local draft sync_all |
| read | Allocate buffer and read the complete draft |
| hash | SHA-256 of that snapshot |
| guards | Object HEAD, tags and prefix listing as a group |
| prepare | Wall time enclosing the four preceding operations including dispatch and join |
| intent | Persist send intent with the computed digest |
| put | Conditional PUT through SDK response validation |
| ack | Persist confirmed ETag |
| finish | Remove completed intent and sync the staging directory |
| fsync | Application syscall including FUSE and tracing overhead |

Do not add the inner stages to prepare. For each individual save, prepare + intent + put + ack + finish fits within the application fsync interval. The difference is reported as other for tail attribution. Phase p95 values may refer to different saves. The two slowest measured candidate fsyncs in each cell are classified by their largest non-overlapping interval. This identifies elapsed time at the client and cannot separate transport, server CPU and disk latency inside PUT.

## Method and reproduction

The three routes are standalone N1 and two single-host four-node D1 routes, pinned A and proxy. Each route and operation uses one VM for two fresh rounds. Each method has three warmups and 30 measurements per size and round. All six execution orders occur five times in measured saves. The p95 is the 29th sorted time. The release limit remains +10% total p95 per cell versus alpha.2. Serial comparisons isolate the scheduling effect. The summary takes the median of per-cell percentage changes without pooling raw latencies across VMs.

From the repository root use Python 3.11 or later. Omit `--report-only` to enforce the limit. See the [native workflow](README.md#reproduction) for new runs with `--phases`. Trace output contains timing values and mode only.

```sh
python3 -B lab/w16_test.py
python3 -B lab/summarize_w16.py docs/w16/phases.jsonl.gz --phases --report-only --run 52407726618 --commit 0f02d557d5266319cb3edc518a1f27647a6fb2e9 | diff - docs/w16/phases.md
python3 -B lab/write_diagnostics.py phases docs/w16/phases.jsonl.gz | diff - docs/w16/tails.md
```
