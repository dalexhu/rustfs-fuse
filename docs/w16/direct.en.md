# W16 · Where truncating opens wait

[中文](direct.zh-CN.md) · [Prior run](paired.en.md) · [Matched phases](open-tail.md) · [Matrix](direct.md) · [Samples](direct.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52437029727) · [First write, directory sync and PUT](barrier.en.md)

**45/48 passed. Keep disabled.** A 1 MiB empty round 2 moved from +22.17% to +1.69%, A 4 KiB rewrite round 1 from +35.72% to −16.76%. Paired also passed both on the same runners, so causality is unresolved. Across 48 cells the median change in p95 against concurrent paired was −0.36% total, +1.14% open and +4.63% draft sync.

Three new misses were all 4 KiB. These intervals come from the save at total rank 29. Independent percentiles are not additive.

- A short round 2 +12.34%. PUT took 26.19 ms and the remote open check 14.79 ms of 60.79 ms total.
- Proxy byte round 1 +28.93%. Write took 74.69 of 101.20 ms. First-write journal time is not isolated within write.
- Proxy short round 2 +17.38%. Of 295.41 ms total, open took 175.46 ms with 174.02 ms private journal work overlapping 7.09 ms of remote checks. Intent install and cleanup took another 43.02 and 54.57 ms.

Among the two slowest saves in each of 36 truncating cells, PUT was the largest measured interval 53/72 times, private open journal four times and draft sync three times. Draft-only changes have limited reach.

### [Stage storage comparison](storage.md) · [Samples](storage.jsonl.gz)

Two isolated ARM64 Linux clusters ran concurrently on A and proxy. Alternate the same direct binary on Docker's writable layer and tmpfs, with three warmups and 30 saves each. Round labels identify historical cells only. Proxy short open p95 fell from 43.97 to 4.71 ms, draft sync from 39.29 to 0.0017 ms while PUT stayed near 8 ms. Proxy byte write p95 fell from 40.34 to 0.0723 ms. Total p95 fell in all five cells. Local storage contributes to tails here. Changing filesystem and durability cannot isolate a physical device or qualify a native build. Retain barriers and measure first-write journal and directory sync separately on persistent volumes.

## What changed

The direct lab policy opens private Editing and Sending journals with O_DSYNC. It waits for a data-only draft sync before taking the snapshot, eliminating the per-save sync thread from paired. This is a combined experiment. Neither the effect of the journal flag nor the cost of thread creation is isolated. Both the directory barrier after rename and the remote conditions remain mandatory. The [retire crash window](retire.en.md) still applies. The policy name does not refer to O_DIRECT. No regular build enables this experiment.

All 48 cells interleave the published alpha.2 binary, paired and direct. Each method has three warmups and 30 measured saves per cell. The budget compares total rank 29 from open through close with alpha.2 using integer nanoseconds. Compare strategies on the same worker. In the three earlier small-file experiments alpha.2 p95 ranged from 61.9 to 79.8 ms for A empty round 2 on a 1 MiB file and 32.0 to 102.0 ms for A rewrite round 1 on 4 KiB. The subsequent paired run saw 256.9 and 198.1 ms on alpha.2 itself. Host conditions can change substantially.

## Reading the traces

- Open includes FUSE dispatch. Remote measures elapsed time until both the metadata and conditional byte probe complete. Temp times the private Editing file write and durability barrier. Overlap covers the joined work including scheduling. Install covers empty draft creation, journal rename, directory sync and local state update. Open other is the residual. Only truncating opens have these spans.
- Draft is the file sync within preparation. Preparation overlaps remote checks and includes digest and private intent work. Intent includes installing Sending. Cleanup combines acknowledgement and retirement. The open and fsync subintervals overlap. Do not sum percentiles.
- The final table counts the largest observed interval in each of the slowest two saves for each of 36 truncation cells per policy. When the local draft sync spans at least the guard duration, split it out of preparation. Otherwise keep preparation intact. The open split uses the longer branch plus the residual. These wall times include scheduling. They cannot identify physical device latency or prove causality.

Repeat native.yml suite direct. Remove --report-only to enforce the 10% gate.

```bash
python3 -B lab/summarize_w16.py docs/w16/direct.jsonl.gz --direct --report-only \
  --run 52437029727 --commit 47804845a77ccf874ea441e99879d81ccf19cb7d | diff - docs/w16/direct.md
python3 -B lab/open_check.py | diff - docs/w16/open-tail.md
```

```bash
python3 -B lab/storage_check.py | diff - docs/w16/storage.md
# Linux x86_64 · W16_DIGEST + dist/packages
bash lab/w16.sh A storage smoke
bash lab/w16.sh proxy storage smoke
```
