# W16 · Cleaning up a confirmed small save

[中文](retire.zh-CN.md) · [Previous six misses](pipeline.en.md) · [Matched cells](retire-matched.md) · [All cells and phases](retire.md) · [Samples](retire.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52424800211) · [Draft sync](data.en.md)

**46/48 passed. The gate remains blocked.** On 2026-12-29 UTC all six previously failing cells were within budget. The other 42 produced two new misses, both on direct D1 node A with 1 MiB originals. N1 and proxy passed all 16 cells each. In this run the eager control missed four cells. The median of 48 paired p95 changes versus eager was −61.77% for confirmation plus cleanup, −3.67% for fsync and −2.91% for total latency. Direct A's median total increased 9.36%. Different hosts and variable tails prevent attributing every cleared cell to the change.

For the byte edit in round 2, total p95 rose from 92.90 to 170.22 ms (+83.24%). For the short write in round 1 it rose from 133.28 to 176.58 ms (+32.48%). In the observations at total rank 29, draft sync took 136.80 and 150.98 ms respectively. Confirmation plus cleanup took under 0.5 ms in each. Instrument draft writeback next while preserving the pre-PUT durability barrier.

All 4,752 saves including warmups and six safety cycles passed correctness checks. All 30 environments cleaned up. The native comparison failed the latency gate. Local replay reproduced its table and decompressed samples byte for byte.

## Recovery boundary

Three previous misses spent 65.6–210.7 ms in acknowledgement at rank 29. The retire experiment keeps the durable Sending record until a conditional PUT returns a strong ETag. For existing same-key objects with both sizes ≤1 MiB it then records confirmation in memory, unlinks the intent and syncs its directory before returning success. This skips replacing the journal with a separate durable Confirmed record. Rename, new keys and unknown PUT results cannot use this shortcut.

A crash before directory sync can leave Sending without a confirmed ETag, or no record. Check remote state independently before acting. There is no automatic replay. A cleanup error fails the save and attempts to persist confirmation again. Linux ARM64 tests exercised invalid acknowledgements and restoration after simulated cleanup failure. They do not establish power-loss behavior. Keep this mode experimental under lab-timing.

## Measurement

Each route, operation, round and size rotates published alpha.2, eager and retire. Drop three warmups and take rank 29 of 30 open-through-close saves per variant. Compare with the same cell's alpha.2 p95 using unrounded nanoseconds. In the matched table, stage deltas use the same-build eager control. Add ack and finish per observation before ranking. For retire these measure unlink and directory sync. Separate runs have different hosts. The 24 larger cells and physical multi-host D2 remain untested here.

Repeat with native.yml suite retire. The linked run used the temporary small suite with retire selected. Remove --report-only to enforce the 10% gate.

```bash
python3 -B lab/summarize_w16.py docs/w16/retire.jsonl.gz --retire --report-only \
  --run 52424800211 --commit 0b3af7a8c2219072277371223ca9bfae6e5daa48 | diff - docs/w16/retire.md
python3 -B lab/pipeline_check.py docs/w16/small.jsonl.gz docs/w16/retire.jsonl.gz --retire | diff - docs/w16/retire-matched.md
```
