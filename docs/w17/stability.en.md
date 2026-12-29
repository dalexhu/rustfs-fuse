# W17 · Three independent double rounds

[中文](stability.zh-CN.md) · [First trial](dsync.en.md) · [All cells](stability.md) · [Checker](../../lab/stability.py) · [Complete edits](cycle.en.md)

**18/18 cells passed on 2026-12-29 UTC.** All 1,944 saves including warmups passed byte and pending-upload checks. All 18 environments cleaned up. Dsync p95 relative to whole PUT ranged from −44.972% to −22.728% on N1, −12.029% to +8.890% on A and −19.787% to +6.924% through the proxy. The closest case was A round 1 of run 52427886542 at 388.273 ms vs 356.574 ms, 3.958 ms inside the limit.

Wave also passed every cell. Dsync beat wave in 8 of 18 cells, with a median paired change of +0.137%. This supports repeatability of the latency result on this workload. There is no consistent advantage to changing the journal default. Keep multipart experimental until end-to-end latency, server cost and recovery are qualified.

## Method

Three workflow dispatches used commit `91f55b78c4077c2fc0dff822d1e48cdef8765954`. Each built its own lab-multipart client. Every route ran two rounds with fresh RustFS environments. N1 is single node. A and proxy use direct and balanced access to a single-host four-node D1 cluster. The runs may overlap in time. They give no evidence about long-duration load or D2.

Within each of 18 cells three persistent mounts rotate PUT, wave and dsync through all six orders. Each method performs 36 one-byte edits across eight blocks of a 64 MiB file. After six warmups the 29th of 30 write-through-fsync times is the p95. Initial open, download and close are excluded. Every cell must stay at or below 110% of its own PUT p95, using integer nanoseconds. The median summarizes ratios only. Separate trials may differ in host, kernel and latency.

For first edits, adding the initial download to the measured upload gives 69 MiB compared with 128 MiB, or 46.09% lower client payload. This arithmetic excludes protocol overhead. Upload alone fell by 92.19% to 5 MiB, with 59 MiB copied by the server and 9–10 requests per edit versus 4 for PUT. This does not establish server cost, open-to-close latency or crash recovery parity.

## Evidence

- [52427878629](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427878629) · [Table / 表格](repeat/52427878629.md) · [Samples / 样本](repeat/52427878629.jsonl)
- [52427883029](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427883029) · [Table / 表格](repeat/52427883029.md) · [Samples / 样本](repeat/52427883029.jsonl)
- [52427886542](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427886542) · [Table / 表格](repeat/52427886542.md) · [Samples / 样本](repeat/52427886542.jsonl)

SHA-256 × 3  `0c420c6308e6d75702ccc2f83cd8edb3c2ab7b94afeadf180a9e84e5a7a2a0fc`

Repeat suite dsync three times. For each run use lab/sparse_cost.py dsync with its run ID and commit to validate the downloaded logs and pack the samples. The checker below revalidates every table, attempt number, sample sequence and environment ID. Omit --report-only to enforce the gate.

```bash
python3 -B lab/stability.py docs/w17/repeat --runs 52427878629 52427883029 52427886542 \
  --commit 91f55b78c4077c2fc0dff822d1e48cdef8765954 --report-only | diff - docs/w17/stability.md
```
