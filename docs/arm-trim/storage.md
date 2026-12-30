# Where RustFS spends time on persistence

[中文](storage.zh-CN.md) · [Tables](roles.md) · [Intervals](roles.jsonl.gz) · [Previous controls](../arm-stability/storage.md)

## Untraced requests

The local ARM64 Linux VM used the [pinned image](../../lab/s3.sh) and Btrfs volumes. Each of two rounds started fresh clusters and reversed control and trace order. Each group ran three warmups and 30 measured conditional S3 PUTs without FUSE, with readback after each and a stale ETag check at the end. The single node replaced 4 KiB with zero bytes. Four nodes with one volume each replaced 1 MiB through A after a one-byte edit. The workloads differ and neither measures W17 multipart edits of 64 MiB.

Control PUT p95 was 15.72 and 18.14 ms on one node and 49.25 and 48.83 ms on four. On one node, PUT latency correlated with virtual device write time at 0.77 and 0.86 and with server runnable wait at 0.12 and 0.24. On four nodes the corresponding pairs were 0.71, 0.81 and 0.51, 0.48. Device time covers the guest including queueing and service. Runnable wait sums across threads. Correlations cannot allocate elapsed time. Both single-node controls showed zero device flushes while every traced request included filesystem syncs. These counters cannot establish physical durability.

## Optimization priorities

A disposable networkless sidecar with the server UID in the test server PID namespace traced sync calls only. Descriptor paths stayed on ephemeral tmpfs. Labels use xl.meta, part. and probe basename matches and temporary path markers. Remaining paths stay unclassified. Labels cannot identify exact source call sites. Tracing increased median PUT time by 45–95%, so use these figures to prioritize investigations.

- Clip intervals to each PUT and merge across threads and nodes. Subtract the union without one class from the complete union to measure time with only that class active. This exposure does not predict a speedup.
- A typical single-node PUT had four calls. Median union share was 44–45%. Temporary path fdatasync accounted for 1.68–1.91 ms of median exclusive time. Each other class accounted for about 1.4–1.5 ms. Test overlap of temporary writes and metadata preparation on the same durable device while checking publication order.
- Four nodes typically made 24 calls. Eight xl.meta fdatasync calls covered a median 15.22–15.39 ms, with 5.82–7.25 ms exclusive versus 2.99–3.52 ms for part data. Unclassified fsync contributed under 0.01 ms of median exclusive time. Instrument metadata preparation and commit separately. Determine whether recovery requires a durable intermediate state before testing parallel preparation across independent objects.
- Restricting every node to its modal sync pattern retained 54/60 single-node and 51/60 four-node windows. Four-node metadata still accounted for 5.70–6.80 ms exclusive. The probe path finished last in all 105 windows. Four-node median time before the first barrier was 15.16–16.78 ms and gaps between barriers totaled 14.24–17.82 ms at the median. Measure encoding, peer waits and publication separately before assigning these gaps to storage.

RustFS and its barriers stayed unchanged. Any proposal to combine barriers needs an unmodified control and interruption tests around temporary writes, rename and acknowledgment. Require a complete old or new version on restart, durable reads of acknowledged writes and rejection of stale writes before untraced retesting. Host power loss remains untested.
