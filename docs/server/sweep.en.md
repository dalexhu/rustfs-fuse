# RustFS 1.1.0 · Encoding, network traffic and concurrency

[中文](sweep.zh-CN.md) · [Prior measurements](README.md) · [All cells](sweep.md) · [Samples](sweep.jsonl) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52421004431) · [FUSE experiment](../w17/compact.en.md)

**Merging adjacent clean ranges saved more time than raising concurrency from four to eight.** For one changed byte of a 64 MiB object, the compact request uploads 5 MiB and copies 59 MiB. Compared with eight fixed parts sent four at a time, it reduces median container CPU by 23.42–24.68% and SDK p95 by 17.66–30.14% across the four D1 comparisons. It still consumes 2.14–2.23 times the median CPU of PUT. Keep PUT available when backend capacity or tail latency matters.

| D1 route and round | PUT p95 ms | Fixed 4 p95 ms | Compact p95 ms | Compact vs PUT | CPU p50 ms, fixed → compact |
|---|---:|---:|---:|---:|---:|
| A 1 | 273.62 | 373.61 | 294.59 | +7.67% | 1213 → 929 |
| A 2 | 289.53 | 359.27 | 286.92 | −0.90% | 1220 → 929 |
| Proxy 1 | 276.45 | 474.30 | 331.35 | +19.86% | 1329 → 1001 |
| Proxy 2 | 281.94 | 377.49 | 310.81 | +10.24% | 1313 → 993 |

## What the server spent time on

* **Encoding and shard writes.** The [copy handler](https://github.com/rustfs/rustfs/blob/6fcef9a75995e4e97ac5c65b07c06ab853b0b8af/rustfs/src/app/multipart_usecase/upload_part_copy.rs#L601-L718) streams the source range into a new part. RustFS [times the awaited encode_with_shard_integrity call](https://github.com/rustfs/rustfs/blob/6fcef9a75995e4e97ac5c65b07c06ab853b0b8af/crates/ecstore/src/set_disk/ops/multipart.rs#L4884-L4919) with its shard writers. Each fixed block produced exactly 264 multipart encode observations, each compact block 144. All 64 MiB still enter the replacement. On A, aggregate encode time per save fell only from 429–437 to 423–426 ms, while part rename time fell from 120–125 to 67–69 ms. The proxy saw larger encode reductions, from 547–614 to 438–442 ms. These are summed elapsed times across concurrent operations, not CPU attribution. They can exceed wall time.
* **Internal transfers.** D1 median aggregate RX/TX was about 128/64 MiB for PUT, 117–118/109–110 for fixed batches and 115–116/110–111 for compact. Subtracting client payload from RX leaves about 64, 109–110 and 110–111 MiB respectively, consistent with TX. This residual includes protocol traffic. The counters cannot separate inter-node payload exactly. Do not add RX and TX or extrapolate to disk or WAN traffic. N1 shares loopback with its worker.
* **Concurrency.** Increasing fixed width from one to four reduced D1 p95 by 14.43–37.72%. Four to eight improved it only 2.63–3.71%. On A, aggregate part commit lock time climbed from 39–41 to 171–182 ms and rename time from 120–125 to 237–238 ms. Admission wait was below 0.02 ms per save in every D1 block. Doubling concurrency increases overlapping work and gives little further latency benefit here. Keep width four as the lab control. Profile shard transport and part commit serialization on physical nodes before tuning the server.

## Measurement contract

The sweep suite uses the [pinned image and isolated topology](README.md), with local stage summaries enabled at sample rate 1 and one-second intervals. Each of three routes ran two independent clusters with block order reversed in round two. Each of six blocks starts with a fresh 64 MiB object and performs 33 chained conditional replacements, rotating one-byte changes across eight positions. All 1,188 saves passed full conditional readback and pending-upload checks. Each block was conditionally deleted. Each cluster confirmed cleanup. The SDK timer excludes seeding, checking and deletion. Routes run on different hosted x86_64 machines. D1 uses four containers and 16 tmpfs drives on one machine. No physical-cluster or FUSE latency is inferred.

Wall times, RX/TX and cgroup CPU exclude the first three saves per block. Each p95 is rank 29 of 30. RX/TX and part wall times are medians. Container sampling includes background work. For each block the host waits for the [RustFS summary writer](https://github.com/rustfs/rustfs/blob/6fcef9a75995e4e97ac5c65b07c06ab853b0b8af/rustfs/src/startup_observability.rs#L82-L129) before and after, differences per-node counters and checks multipart encode counts. Stage columns average all 33 saves including warmups. The PUT dashes indicate inapplicable multipart metrics. Individual stage timers may overlap. The client block order is counterbalanced, without claiming causal isolation of each change.

Replay from the repository root or dispatch native.yml with suite=sweep for new measurements.

```bash
python3 -B lab/sparse_cost.py sweep docs/server/sweep.jsonl --run 52421004431 \
  --commit 9fd760c93912150e2be72f6804e070166f82144e | diff - docs/server/sweep.md
```
