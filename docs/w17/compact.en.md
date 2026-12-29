# W17 · Smaller uploads and fewer clean ranges

[中文](compact.zh-CN.md) · [Rolling policy](smart.en.md) · [RustFS stages](../server/sweep.en.md) · [Batch checkpoints](wave.en.md)

**Client upload reached 5 MiB per measured one-byte edit of 64 MiB on all three routes.** That saves 92.19% versus full PUT and 37.5% versus fixed 8 MiB upload. The remaining 59 MiB is copied on the server. This does not reduce the replacement object's size, initial download or physical disk writes by the same percentage.

## Balanced clean ranges

[Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52421135802) · [Table](compact.md) · [Samples](compact.jsonl)

The compact variant splits each clean side into balanced ranges of at most 24 MiB. Calls fell from 15 to 11–12 (11.37 on average), against four for PUT. D1 median latency improved versus fixed copy in all four cells, but p95 against PUT exceeded the 10% limit in all four. Direct A was +67.09% and +29.17%, proxy +37.02% and +19.99%. A round 1 even trailed fixed copy by 10.86%. N1 passed both rounds. A green collection job alone does not establish the performance result.

## One copy per clean side

[Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52422635750) · [Table](minimal.md) · [Samples](minimal.jsonl)

The minimal variant leaves both clean sides unsplit. In 648 saves including warmups, the candidate sent 9–10 requests per measured save (mean 9.87). Both variants still uploaded exactly 5 MiB. Relative to balanced ranges, D1 p95 improved in three cells but worsened by 19.01% in A round 2. Fewer requests also mean a single copy can span 59 MiB. There is less parallel work available.

| Route | p95 vs PUT, rounds 1 / 2 | p95 vs balanced, rounds 1 / 2 |
|---|---|---|
| N1 | −13.53% / −30.42% | −0.87% / +4.87% |
| A | +21.65% / +27.43% | −10.63% / +19.01% |
| Proxy | +13.20% / +8.16% | −9.44% / −4.72% |

**Keep both variants experimental.** Three of six minimal cells exceeded PUT +10%, all in D1. Both runs passed content, traffic, upload cleanup and mount checks (648 saves each). The separate server experiment measured balanced ranges only. It cannot establish the CPU cost of the minimal variant.

## Scope and correctness

These are forced lab paths on a loopback endpoint with lab-multipart. Neither changes the rolling policy or normal PUT. For same-size objects of at least 32 MiB with a single dirty 8 MiB block, track the full bounding interval of accepted writes. Fit a 5 MiB upload around it only if no non-final part would be too short. A final part can be shorter. Otherwise keep the fixed dirty-block plan, or PUT when multipart is ineligible. Journal the planned offsets, upload flags and ordered progress. Retain source and destination conditions, whole-file drafts, and the prohibition on retrying an uncertain completion via PUT.

The two runs use the [persistent mount method](smart.en.md), three mounts of the same executable per run, one descriptor each and one edit at a time. Each variant rotates through the eight blocks over 36 saves per round, dropping six warmups for latency. The offset is near the beginning of each block. Timers include write through fsync. Initial open, 64 MiB download and final close are excluded. Adding the initial download once for a single edit gives 69 MiB of body traffic versus 128 MiB, a 46.09% reduction. This is arithmetic, not a separate open-to-close benchmark. Compare only against controls from the same run. D1 shares one machine and tmpfs.

ARM64 smoke tests also covered a shifted window, a 123-byte tail, disjoint edits, a boundary crossing, resizing, clean sync, conflict and lost completion. They checked bytes, pending uploads and recovery exports on failure. Use native.yml suites compact and minimal to repeat. Add --require-budget to gate p95.

```bash
python3 -B lab/sparse_cost.py compact docs/w17/compact.jsonl --run 52421135802 \
  --commit b88ae56994802305429a6d4c0f86c1581a5febca | diff - docs/w17/compact.md
python3 -B lab/sparse_cost.py minimal docs/w17/minimal.jsonl --run 52422635750 \
  --commit 65ec81d3038276832d03288b0bb64beaeb9f990a | diff - docs/w17/minimal.md
```
