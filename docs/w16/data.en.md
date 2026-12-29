# W16 · Data-only draft synchronization

[中文](data.zh-CN.md) · [Prior run](retire.en.md) · [Paired cells](data-matched.md) · [All stages](data.md) · [Samples](data.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52426384279) · [Parallel sync](paired.en.md)

**47/48 within budget. The gate failed.** Both previous misses cleared on direct D1 node A. The 1 MiB byte edit in round 2 went from +83.24% to −8.71% relative to each run's alpha.2. The round 1 short write went from +32.48% to −33.20%. N1 and proxy passed all cells. Content and traffic checks passed on 4,752 saves including warmups and six safety cycles passed. All 30 environments cleaned up. The generated table and uncompressed samples matched native replay.

A new 1 MiB rewrite miss on A in round 1 reached 89.53 ms vs 73.55 ms (+21.72%). For that observation at total rank 29, draft sync took 0.58 ms, opening 18.84 ms, intent installation 20.87 ms and PUT 38.70 ms. The draft sync p95 of 18.91 ms comes from a different observation. Adding stage percentiles would misattribute this tail.

The same-build retire control missed two cells. Median paired p95 changes against retire were −0.21% for draft sync, +0.05% for fsync and +0.18% overall. These measurements do not establish a systematic speedup. Keep the change experimental.

The two preceding A misses spent 136.80 and 150.98 ms in draft sync at rank 29. The lab-timing data mode uses sync_data on drafts up to 1 MiB, including length changes. It keeps the barrier before reading and hashing the draft, installing Sending and issuing PUT. File timestamps are unnecessary for byte recovery. Intent, directory and confirmation handling are unchanged from retire, including its crash window. A data-only barrier can still require filesystem metadata work.

The 48 cells rotate alpha.2, retire and data on the same worker. Each method has three warmups and 30 measured open-through-close saves per cell. Compare rank 29 to alpha.2 in unrounded nanoseconds. Stage changes in the matched table compare with retire on the same worker. Prior results used different workers. The native performance build predates the [local write fixes](../write-regression.en.md). No 64 MiB or physical multi-host claims.

Repeat with suite data. Omit --report-only to enforce the gate.

```bash
python3 -B lab/summarize_w16.py docs/w16/data.jsonl.gz --data --report-only \
  --run 52426384279 --commit b56a32368cbe343304aa07793960ac5fbb48568f | diff - docs/w16/data.md
python3 -B lab/pipeline_check.py docs/w16/retire.jsonl.gz docs/w16/data.jsonl.gz --data | diff - docs/w16/data-matched.md
```
