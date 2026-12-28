# W16 · Concurrent checks for existing objects

[中文](guards.zh-CN.md) · [First experiment](README.md) · [All 72 comparisons](guards.md) · [Samples](guards.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52404628438) · [fsync stage analysis](phases.en.md)

**The full p95 gate failed in 6 of 72 cells.** The original seven cells now pass, with p95 down 2.30% to 29.11% against their paired references. They represent five distinct workloads. Four met the budget in both rounds. The N1 1 MiB rewrite missed in round one instead of round two. This workload remains unresolved.

All 4,752 saves including warmups passed content and traffic checks. All six safety runs and 30 cleanups passed. The workflow's comparison step correctly rejected the release gate. The six new misses all had lower median total time. Four were empty saves. On A, truncating a 4 KiB object to zero failed in both rounds. In round two, the two slowest candidate saves spent 182.2 and 193.3 ms in fsync and only 8.4 and 7.9 ms in open. In 11 of the 12 slowest candidate saves across these six cells (two per cell), fsync took longer than open. That interval includes local synchronization, checks, upload and journal work. The data cannot distinguish backend latency from local I/O or scheduling. Keep the gate closed and instrument those steps separately before attributing the spikes.

## What changed

Three of the original seven misses involved one-byte in-place edits. These still read the original object. Four involved full rewrites. The original timing traces show variation during both open and fsync. They do not establish a single cause for every tail spike.

- HEAD and GetObjectTagging can proceed together. On a qualifying truncating open the conditional range probe runs alongside them. Only a matching 304 with both other checks successful allows the empty stage. The original size limit, quota, exclusive writer and durable intent still apply.
- During an ordinary save the object and prefix checks now run together after the draft is synced and read. The client waits for every response, prioritizes the original HEAD error over tag errors and checks the listing before recording the send intent. The PUT condition is unchanged. Rename continues to check both paths separately.
- At most three read requests overlap per check. The request counts for successful operations are unchanged. A rejected operation may now issue other read checks that previously would have been skipped. The checks provide no atomic snapshot of metadata, tags or child keys. The isolated single-writer restriction remains.

A local loopback test withholds all three responses until all requests arrive. A stale HEAD, denied tagging and a matching probe or denied LIST must return ESTALE. A rejected open leaves no stage. A rejected commit retains the draft. The Linux ARM64 combined build also passed the W16 safety suite.

## How to read the results

Test commit `bda14382a4b56edcf496222c4f9791627a09ac72` isolates W16 from W17. Each route and workload pairs the published alpha.2 and candidate on one GitHub-hosted Linux x86_64 VM. The first seven rows below follow the previous failures. Any additional rows are newly over budget. Each delta uses its own run's alpha.2 reference. Absolute times across different runners cannot isolate a code change. Phase deltas use independent p95 values and cannot be added. The limit applies to total p95 before rounding. Each cell has 30 measured pairs after three warmups. D1 has four nodes on one host.

| Route | Op | Round | B | Old Δ | Alpha.2 p95 ms | New p95 ms | New Δ | Open Δ | fsync Δ | ≤10% |
|---|---|---|---|---|---|---|---|---|---|---|
| A | byte | 1 | 4096 | +12.57% | 71.22 | 50.49 | -29.11% | -7.22% | -17.86% | PASS |
| A | byte | 2 | 4096 | +13.38% | 65.98 | 50.41 | -23.60% | -30.64% | -19.32% | PASS |
| N1 | rewrite | 2 | 1048576 | +46.71% | 30.26 | 25.47 | -15.83% | -54.84% | +3.94% | PASS |
| proxy | byte | 2 | 1048576 | +26.43% | 73.19 | 71.50 | -2.30% | +11.63% | +6.78% | PASS |
| proxy | rewrite | 1 | 4096 | +14.35% | 45.51 | 40.88 | -10.17% | -35.27% | +2.37% | PASS |
| proxy | rewrite | 1 | 1048576 | +23.58% | 72.20 | 56.33 | -21.97% | -35.09% | -12.53% | PASS |
| proxy | rewrite | 2 | 4096 | +28.97% | 47.66 | 41.31 | -13.33% | -36.60% | -11.18% | PASS |
| A | empty | 1 | 4096 | -8.48% | 131.35 | 145.43 | +10.71% | -73.16% | +38.90% | FAIL |
| A | empty | 2 | 4096 | -17.93% | 74.05 | 190.68 | +157.51% | -34.53% | +194.08% | FAIL |
| N1 | rewrite | 1 | 1048576 | -43.35% | 32.25 | 41.47 | +28.61% | +11.23% | +57.46% | FAIL |
| proxy | byte | 2 | 4096 | -6.08% | 51.06 | 59.96 | +17.41% | +18.21% | +5.45% | FAIL |
| proxy | empty | 1 | 4096 | -27.37% | 163.94 | 214.91 | +31.09% | -37.07% | +35.57% | FAIL |
| proxy | empty | 2 | 1048576 | -12.43% | 88.23 | 124.63 | +41.25% | -70.70% | +182.43% | FAIL |

From the repository root, omit `--report-only` to enforce the 10% gate. See the [original workflow](README.md#reproduction) to repeat with a new test ref.

```sh
python3 -B lab/w16_test.py
python3 -B lab/summarize_w16.py docs/w16/guards.jsonl.gz --report-only --run 52404628438 --commit bda14382a4b56edcf496222c4f9791627a09ac72 | diff - docs/w16/guards.md
```
