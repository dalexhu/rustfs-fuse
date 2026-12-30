# RustFS persistence, virtual disk and scheduling

[中文](storage.zh-CN.md) · [Counters](costs.md) · [Measurements](costs.jsonl.gz) · [Previous placement experiment](../arm-lean/storage.md)

## Method and attribution limits

One local ARM64 OrbStack Linux VM, kernel 7.3.7-orbstack. RustFS uses the [pinned image](../../lab/s3.sh) at manifest SHA256 `2b7ab5b97481d4670de29826b09999ec809ad94e1825cec39642023477742620`. The client issues conditional S3 PUTs without FUSE. Single and ram replace 4 KiB with zero bytes on one node. Volumes and ram4 replace 1 MiB after a one-byte change via A with one drive per node on four nodes. Compare Btrfs with tmpfs **within** each workload. These are disposable logical drives on a shared host.

Two rounds reverse both cluster order and control/trace order. In each of eight clusters each mode has three warmups and 30 measured replacements. Seeding, readback and stale ETag rejection are outside the timer. Both modes sample counters. Only trace attaches strace to the RustFS process in each test container, under the same UID in a networkless sidecar. That changes scheduling and latency. Use control for user-facing timing and trace for syscall composition. No request contents, credentials or filesystem paths are retained in the trace archive.

- **Persistence.** Match fsync, fdatasync, msync and syncfs intervals to the client PUT window on the same guest clock. Clip at request boundaries and merge overlapping intervals across threads and nodes. The union measures wall time with at least one sync call active. It may include unrelated background work. It cannot establish that every call blocked the response or prove survival of a power loss.
- **Device.** Read the virtual block device associated with container cgroup I/O. Server write bytes and completed operations are cgroup counters. Diskstats are guest-wide. Weighted I/O time divided by sample length approximates average outstanding work, combining queued and in-service I/O. Write ms/op includes device service. Neither metric isolates queue-only latency. Sample a second, similarly sized quiet interval with the client paused after each PUT. Background writes may continue in either interval. Device flush counts need not equal filesystem sync counts.
- **Scheduling.** Sum per-thread schedstat execution and runnable wait for RustFS threads present on both sides of each window. Report thread churn and cgroup CPU throttling. Totals can exceed elapsed time under concurrency. Guest CPU steal is measured in coarse ticks across vCPUs. It is not a direct measurement of macOS hypervisor dispatch. Counters bracket the request and include collection overhead. Avoid adding these overlapping components or subtracting them from PUT time to infer an unexplained remainder.

## Results

Times are in milliseconds, round one / round two. Sync share is the median of per-request union time divided by traced PUT time.

|Layout|Control PUT p95|Sync calls p50|Sync union p50|Sync share|Runqueue wait p50|
|---|---:|---:|---:|---:|---:|
|Single Btrfs|18.34 / 26.69|4 / 4|4.85 / 4.27|61% / 48%|0.74 / 0.98|
|Single tmpfs|2.05 / 6.16|4 / 4|0.022 / 0.009|0.65% / 0.32%|0.59 / 1.02|
|Four Btrfs|40.23 / 39.17|24 / 24|17.33 / 17.19|50% / 50%|21.40 / 25.07|
|Four tmpfs|10.84 / 10.47|24 / 24|0.63 / 0.46|2.29% / 2.00%|12.56 / 13.72|

**Storage is the first place to investigate on persistent nodes.** The typical traced four-node replacement had 12 fdatasync and 12 fsync calls. Summed durations were about three times the union. At the two traced Btrfs p95 requests, sync windows covered 23.10 of 41.25 ms and 24.57 of 42.88 ms. Trace raised median four-node tmpfs latency 168% and 147%, so its absolute timings cannot predict untraced performance.

On four Btrfs nodes the median cgroup writes were 2,140 / 2,144 KiB for a 1 MiB replacement. Device weighted time per elapsed ms was 0.835 / 0.850 versus 0.006 / 0.007 when quiet. Mean device write time was 0.43 / 0.51 ms per completed write. This shows repeated I/O and overlap without demonstrating sustained queue saturation. The single-node tmpfs control in round one saw zero RustFS block writes despite 14.27 guest-wide outstanding operations on average, a clear warning against attributing unrelated VM disk activity to the service.

In each group of 30 controls, Pearson correlations between request latency and accumulated device write time were 0.97 / 0.98 on single Btrfs and 0.83 / 0.67 on four Btrfs nodes. Corresponding runnable-wait correlations were −0.04 / −0.25 and 0.42 / 0.61. Longer requests also have longer observation windows. These correlations rank follow-up probes and cannot establish causation. No cgroup throttle time was reported. Four-node Btrfs steal fractions were 0.46% / 0.13%, only seven and two ticks. Guest runqueue contention is measurable, but there is insufficient evidence to attribute a fixed millisecond cost to the hypervisor.

Keep the durability barriers. Next collect block submission, dispatch and completion timestamps on dedicated devices together with host vCPU scheduling data. Compare the same workload on bare metal. This would separate queue delay, service time and guest descheduling. The conditional PUT profile does not measure multipart copy internals.

A pilot, an incomplete sync trace and a run with a cleanup race were excluded. The race was resolved by waiting for the tracing sidecars to exit. The affected resources were removed and the measurements repeated.
