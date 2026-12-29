# W17 · Streaming the draft and batching part checkpoints

[中文](wave.zh-CN.md) · [Previous three misses](compact.en.md) · [All measurements](wave.md) · [Samples](wave.jsonl) · [Native collection](https://github.com/dalexhu/rustfs-fuse/actions/runs/52424970846) · [First edit](dsync.en.md)

**5/6 passed on 2026-12-29 UTC. The gate remains blocked.** Both previous A misses cleared. Proxy round 1 remains above budget. No new misses. All four D1 p95 values improved against the same-run minimal control. On N1, wave was 21.013% slower than minimal in round 1 and 26.080% faster in round 2. Both N1 rounds passed against PUT.

|D1|Round / 轮次|Previous minimal vs PUT|Current minimal vs PUT|wave vs PUT|wave vs minimal|
|---|---|---|---|---|---|
|A|1|+21.648%|+17.071%|−1.852%|−16.164%|
|A|2|+27.425%|+7.993%|−4.671%|−11.727%|
|proxy|1|+13.203%|+17.348%|+10.564%|−5.781%|
|proxy|2|+8.163%|+9.036%|−8.554%|−16.132%|

Proxy round 1 recorded 460.642 ms against 416.630 ms for PUT, exceeding the budget by **2.349 ms**. In the total rank 29 observation (rep 7), pwrite took 33.396 ms and fsync took 427.246 ms. Median pwrite was 0.802 ms. The first write persists Editing before modifying the draft. These measurements cannot separate that barrier from scheduling or FUSE overhead. Keep the barrier and time its stages separately before changing recovery behavior. Do not substitute fsync alone for the total.

All 648 saves including warmups passed content and pending-upload checks. Wave still uploads 5 MiB and copies 59 MiB per edit, reducing client upload by 92.19% against PUT. This costs 9–10 requests versus 4. It does not quantify server disk or network savings.

## Design and recovery

For an eligible same-size edit with one upload range, wave syncs the full draft, computes SHA-256 over it in 1 MiB blocks and keeps only the upload window in the snapshot. This overlaps with read-only guards. The private Sending record must be installed before mutation. Each upload range is checked before starting multipart. The partial snapshot cannot be used for whole PUT. Several dirty ranges still require a full snapshot.

After saving the upload ID, wave checkpoints ordered ETags once per drained batch of up to four parts, before the next batch or completion checks. A crash can leave recent ETags missing. Inspect the pending upload manually. There is no automatic resume. Source and destination preconditions and the second guard remain. The experiment requires lab-multipart and explicit w17-wave selection on the isolated lab endpoint. Default behavior is unchanged.

Linux ARM64 D1 smoke tests on direct A and proxy covered conflict, lost completion, shifted window, short tail, disjoint writes, boundary crossing, resize and clean sync. These tests do not simulate power loss.

## Measurement

Three persistent mounts of one executable rotate PUT, minimal and wave through six orders. Each edits one byte in a 64 MiB file across eight blocks. Per route and round, discard six warmups per method and rank 30 write-through-fsync observations. Opening, initial download and closing are excluded. D1 uses four nodes on one host with tmpfs. D2 remains pending. Compare within each run because host performance varies.

The linked workflow collected samples. Replay enforces the unrounded p95 limit against same-run PUT with --require-budget. Use suite wave to repeat with the integrated checker.

```bash
python3 -B lab/sparse_cost.py wave docs/w17/wave.jsonl --run 52424970846 \
  --commit 344398b25dad2580ffaaa4a267843ef555e3404a | diff - docs/w17/wave.md
```
