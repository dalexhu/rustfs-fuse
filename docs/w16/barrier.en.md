# W16 · First write, directory sync and PUT

[中文](barrier.zh-CN.md) · [Previous](direct.en.md) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52440128447) · [Matrix](barrier.md) · [Analysis](barrier-tail.md) · [Samples](barrier.jsonl.gz)

**44/48 passed. Gate failed.** 4,752 saves include 432 warmups. Median total p95 change across 48 cells versus concurrent direct was −3.58%. The two prior 4 KiB misses on A short and proxy byte fell to −23.23% and −18.55% against alpha.2. Concurrent direct passed both too. Proxy short persisted alongside three new misses. Rows describe the actual total rank-29 save.

|Cell|vs alpha.2|Attribution|
|---|---|---|
|Proxy short 4 KiB R2|+69.79%|189.08 ms total, 168.47 ms private open journal, 10 ms upstream PUT|
|A empty 4 KiB R2|+90.76%|119.67 ms total, 98.17 ms private open journal|
|A empty 1 MiB R2|+15.58%|285.20 ms total, 249.46 ms Editing directory sync|
|A short 1 MiB R1|+25.03%|47.82 ms total, 24.43 ms client PUT, 23 ms upstream response|

Median cell p95 for first temporary byte-edit journals rose from 0.619 to 0.896 ms. Of 1,440 measured saves, 71 had at least one directory sync at or above 10 ms. Of those, 62 also had upstream response at or above 10 ms. Co-occurrence cannot identify a cause. The client measured 824 PUTs at or above 10 ms and Nginx measured 815 upstream responses at or above 10 ms. Preserve durability and avoid blind retries.

## Isolating private journal sync

[Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52442081631) · [Matrix](buffered.md) · [Analysis](buffered-tail.md) · [Samples](buffered.jsonl.gz)

The buffered trial changes Prepared temporary files from O_DSYNC to a regular write followed by fdatasync. First Editing on a byte edit retains O_DSYNC. All three directory barriers remain. Rotate concurrent alpha.2, barrier and buffered. Initial dispatch 52441043056 produced no jobs before redispatch of the same commit. No pooling.

Against alpha.2 the original targets measured −1.85% A short, −2.28% proxy byte and −14.18% proxy short. Concurrent barrier passed these too. The four misses above cleared but five new misses yielded **43/48 passing cells**. Median total p95 change versus concurrent barrier was only −0.28%. Temporary records taking at least 10 ms fell from 21 to 14 and saves with a directory sync of at least 10 ms fell from 28 to 24.

At total rank 29 among new misses, two N1 empty saves spent 20.03 and 12.93 ms on the private record. N1 rewrite spent 25 of 33.65 ms upstream on PUT. A byte and rewrite spent 23 and 21 ms upstream. Neither policy reliably eliminates misses. Keep regular builds unchanged and repeat on fixed persistent volumes under stable load.

```bash
python3 -B lab/summarize_w16.py docs/w16/buffered.jsonl.gz --buffered --report-only | diff - docs/w16/buffered.md
python3 -B lab/tail_analysis.py buffered | diff - docs/w16/buffered-tail.md
```

## Interpretation

Rotate published alpha.2, concurrent direct and barrier on Linux x86_64. Each cell uses three warmups and 30 measured saves per method. Compare rank 29 from open through close against alpha.2. Three routes, four operations, two sizes and two rounds yield 48 cells. Six safety runs are separate.

For a first non-truncating write to an existing small object, barrier uses O_DSYNC on the private Editing file before rename and parent sync. Truncating opens still prepare a private record alongside remote checks. Draft sync now overlaps private Sending preparation. Both and the remote guards must succeed before install. Retain three directory barriers, conditional PUT and the [retire crash boundary](retire.en.md). This combined experiment cannot isolate a single flag.

- Editing temp covers serialization, creation, write and sync for one-byte edits. Truncating opens measure private preparation overlapping remote checks. The three dir values time only directory fsync within enclosing spans.
- PUT measures the client call. Nginx upstream header and full measure through response headers and the full upstream response in milliseconds. Transport and waiting are included. These intervals cannot isolate encoding or storage. Baseline lacks internal client timers.
- Stage p95s are independent. Attribution uses the actual total rank-29 save per method. Never add percentiles across samples. The 10 ms diagnostic threshold is separate from the +10% per-cell release limit.

Select barrier in the native workflow. Remove --report-only to enforce the gate.

```bash
python3 -B lab/summarize_w16.py docs/w16/barrier.jsonl.gz --barrier --report-only \
  --run 52440128447 --commit 025a85660068e74868466d922a00233f702f9202 | diff - docs/w16/barrier.md
python3 -B lab/tail_analysis.py barrier | diff - docs/w16/barrier-tail.md
```
