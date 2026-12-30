# W16 / W17 local tail latency and memory trials

[中文](README.zh-CN.md) · [RustFS storage analysis](storage.md) · [Replay](replay.md) · [Samples](samples.jsonl.gz) · [Initial and W17 hashes](SHA256SUMS) · [Final W16 hash](guard.sha256)

Following the [previous protocol](../arm-transfer/README.md), run real Linux FUSE mounts and disposable RustFS clusters on ARM64 Docker. Timings are staggered. Compare policies within each round and client binary. Default mount behavior is unchanged. Native x86_64 and physical multi-host qualification remain open.

## W17 retain one clean closed stage

Through direct route A with four nodes and four tmpfs drives each, reopen a 64 MiB object, edit one byte, fsync, close and separately verify all bytes. Reuse reads the entire file after a commit to create an in-memory copy. Park retains the existing file and descriptor after the last handle closes, at most one per mount, counted against the disk staging quota. Each mode has three warmups and 30 measured edits per round.

|Round|Peak RSS MiB|Open p95 ms|Fsync p95 ms|Cycle p95 ms|
|---|---:|---:|---:|---:|
|1|97.75 → 40.04|14.39 → 4.28|312.76 → 199.78|326.85 → 209.80|
|2|102.79 → 40.40|15.56 → 5.25|278.81 → 198.59|292.54 → 207.12|

Park won 59 of 60 paired cycles. Both modes download 64 MiB initially, then no object payload on a hit. Each still uploads 5 MiB and copies 59 MiB. Median aggregate network traffic stayed near 226 MiB. RSS excludes some kernel page cache and cannot establish host-wide memory savings.

Reopen checks device, inode, length and ctime, then revalidates the remote version, metadata, tags and GET 304. Switching objects, truncation and unmount evict the cache. A crash can leave a clean file without a journal. Offline recovery processes journaled drafts only. Tests cover same-size remote replacement, read denial, switching, local truncation, fresh download and truncate-save. An initial local damage test did not surface the expected ESTALE. That trial was discarded. Both reruns passed after local damage was changed to EIO. Independent objects exercised 24 multipart faults and cleanup.

## W16 overlap draft sync

N1 truncates 4 KiB to zero on a Btrfs stage. A edits a byte in 1 MiB on a worker-layer stage. Linked is the original control and sha256 uses the previous explicit checksum. Early starts draft sync before reading and hashing. Installation of the Sending record still waits for both local barriers and remote guards. All three directory syncs and the conditional PUT remain.

The first phase used three warmups and 30 timed saves per cell. A total p95 fell 4.16% and 7.68% against linked. Empty drafts offer no meaningful reads to overlap. N1 rose 23.53% and 8.53%. The final policy overlaps only nonempty data and follows linked for zero bytes. Lab mode probe preserves the unfiltered control.

The guard round used a separate build, three warmups and 60 timed saves per policy across all six execution orders, with p95 at rank 57. Both cycle tails met the linked +10% budget. N1 moved from 15.36 to 14.16 ms on identical code paths, so treat the difference as noise. PUT itself rose from 6.07 to 7.65 ms. A moved from 31.83 to 30.29 ms, down 4.83% against linked and 16.25% against the explicit checksum at 36.17 ms. A fsync moved from 21.46 to 21.65 ms and still warrants monitoring. Both phases separately checked denied access, conflicts, quota and crash recovery. These findings cover only the two targeted cells.

## Reproduction

The first block replays offline. Run the second in a fresh checkout with the [local lab setup](../w17/arm.en.md). Early repeats the unfiltered trial and guard uses the final policy. Build and timing environments can affect results. Packing verifies the recorded hashes and refuses to overwrite prior archives.

```sh
python3 -B lab/arm_lean.py | diff - docs/arm-lean/replay.md
python3 -B lab/arm_lean_test.py
```

```sh
bash lab/arm_build.sh
mkdir -p dist/lean dist/guard
cp -R dist/arm/packages dist/lean/
cp -R dist/arm/packages dist/guard/
bash lab/arm_lean.sh early
bash lab/arm_lean.sh park
bash lab/arm_storage.sh
bash lab/arm_lean.sh guard
```
