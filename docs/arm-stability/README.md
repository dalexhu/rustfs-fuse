# W16 and W17 · local stability rounds

[中文](README.zh-CN.md) · [Replay](fuse.md) · [Raw samples](fuse.jsonl.gz) · [SHA256](clients.sha256) · [Server analysis](storage.md) · [Release assessment](release.md)

## Protocol

Starting at 18eac8d, reuse the exact [W16 guarded build](../arm-lean/guard.sha256), [W17 client and local alpha.2 control](../arm-lean/SHA256SUMS). The harness verifies the control but times policies within each lab binary. All runs use Linux ARM64 Docker and real FUSE. No release archive was built. Every route gets a fresh cluster, with ordering rotated across three rounds. Timings run serially on one host. Each policy starts with three warmups. Use nearest-rank p95 and evaluate the +10% complete-cycle budget **per round**. The pooled row recomputes percentiles from individual samples. Wins count faster paired cycles.

- W16 N1 truncates a 4 KiB object to zero on a Btrfs stage. The guarded policy deliberately follows linked for zero-length output. Any difference measures run variability. A edits one byte in 1 MiB on a worker-layer stage via one fixed endpoint of a four-node, 16-tmpfs-drive RustFS cluster. Here early starts draft sync before local reading and hashing. Each policy gets 60 measurements per round in all six orders. Linked is the reference and sha256 the earlier explicit checksum trial. The rightmost timings all belong to the same save at the candidate total p95. Separate safety clusters exercise denied GET, concurrent replacement and deletion, quota, metadata, open descriptors, zero-byte publication and interrupted draft export.
- W17 A edits a byte in 64 MiB, comparing a retained clean stage (park) with the in-memory copy (reuse). Each round uses 30 measured offsets with alternating order. Both download the cold object once. Each hit revalidates access and version, downloads no object payload, uploads 5 MiB and copies 59 MiB. Full readback occurs outside the timer. Peak RSS is process memory, excluding some kernel caching. One clean stage can occupy quota until eviction. Checks include remote replacement, permission denial, file switching, local damage, redownload and truncation. Fault cases on independent objects cover rejection, lost replies and client termination during copy, upload, completion and abort.

## Results

All nine per-round comparisons stayed within the complete-cycle budget. The two W16 workloads do not establish a full-matrix pass.

|Case|Total p95 change by round|Pooled total p95 in ms|Pooled sync p95 change|
|---|---|---:|---:|
|N1 truncate|+5.74%, +1.51%, −1.64%|33.16 → 33.48|+12.95%|
|A one-byte edit in 1 MiB|−9.89%, +0.84%, −6.35%|30.33 → 28.63|−1.87%|
|A repeated edits in 64 MiB|−10.00%, −25.29%, −13.27%|249.76 → 209.90|−18.68%|

N1 sync p95 rose 20.51%, 14.48% and 4.08% despite using the same scheduling path. Keep this as a noise control and repeat on the target storage. A won 100/180 W16 cycles. W17 won 87/90, with peak process RSS falling from 104.98 to 40.60 MiB across the trials. All six W16 safety runs and 36 W17 fault cases passed. Nine expected orphan uploads were matched to journal entries and cleaned. These local trials do not test host failure or power interruption.

## Reproduction

From the repository root, the first block validates archived results offline. Fresh measurements require [the original local Docker setup](../w17/arm.en.md), Linux ARM64, FUSE, strace and matching clients in dist/guard/packages. The second block runs in a fresh checkout with the client artifacts. Only use the disposable clusters. Packing is separate from replay and refuses to overwrite archives.

```sh
python3 -B lab/arm_stability.py | diff - docs/arm-stability/fuse.md
python3 -B lab/arm_costs.py | diff - docs/arm-stability/costs.md
python3 -B lab/arm_stability_test.py
```

```sh
(cd dist/guard/packages && shasum -a 256 -c ../../../docs/arm-stability/clients.sha256)
bash lab/arm_stability.sh
bash lab/arm_costs.sh
```
