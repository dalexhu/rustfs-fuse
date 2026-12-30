# RustFS 1.1.0 · Cost of a one-byte edit

[中文](README.zh-CN.md) · [Measurements](summary.md) · [Samples](raw.jsonl) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52412012611) · [FUSE policy](../w17/smart.en.md) · [Concurrency and encoding](sweep.en.md)

**Saving client bandwidth can increase server work.** With four nodes on one host, replacing one dirty 8 MiB part of a 64 MiB object took 2.47–2.67 times the median aggregate container CPU of a conditional PUT. Median node TX rose from about 64 to 109 MiB, even as node RX dropped from about 128 to 117 MiB. Each direction counts internal traffic at its respective endpoint. Adding the two would double-count inter-node transfers. Do not infer disk or WAN bytes from these counters.

| Route | PUT p95 ms, rounds 1 / 2 | Copy p95 ms | PUT CPU p50 ms | Copy CPU p50 ms |
|---|---|---|---|---|
| Single | 332 / 319 | 145 / 131 | 290 / 297 | 256 / 257 |
| Direct A | 251 / 242 | 358 / 291 | 358 / 365 | 894 / 901 |
| Proxy | 275 / 270 | 392 / 340 | 365 / 393 | 977 / 1049 |

On D1, two batches of four parts occupied 219–250 ms at p50. Creating the upload took about 8 ms and completion 41–43 ms. These are separate medians. Start by investigating part transfer and encoding before optimizing completion. On N1 the copy path reduced both latency and CPU in this SDK test. The FUSE client also persists part progress and has different transport costs. Compare methods within a route and round only.

The [1.1.0 source](https://github.com/rustfs/rustfs/blob/6fcef9a75995e4e97ac5c65b07c06ab853b0b8af/rustfs/src/app/multipart_usecase/upload_part_copy.rs#L601-L718) opens a source stream and passes a reader to put_object_part. The [storage path](https://github.com/rustfs/rustfs/blob/6fcef9a75995e4e97ac5c65b07c06ab853b0b8af/crates/ecstore/src/set_disk/ops/multipart.rs#L4884-L4919) contains shard encoding and integrity work. The tag matches the D1 version suffix. These are plausible contributors. Container counters cannot attribute CPU to individual functions. A next test should vary part concurrency at constant load and measure stage histograms, CPU and tail latency on physical hosts.

## Method and limits

The server suite uses the [pinned image](../../lab/s3.sh) and disposable Linux x86_64 runners. D1 has four containers with four tmpfs drives each. A targets one frontend, proxy uses the gateway. Each route ran twice with new clusters. Each round rotated four operations for 33 repetitions and dropped three warmups per operation. All 792 operations had conditional readback, full byte comparison, pending-upload checks and conditional deletion outside the measurement. D1 readback uses node D. Empty and small replace 4 KiB with zero or 4096 bytes. PUT and copy replace 64 MiB after changing one byte in a rotating part. Copy uses seven conditional range copies, one upload and conditional completion. No FUSE mount participates.

p50 and nearest-rank p95 (29th of 30) measure SDK wall time. CPU is the sum of cgroup v2 usage deltas for RustFS containers. RX/TX use loopback in the shared N1 namespace and eth0 per D1 node. Non-percentile columns show medians. The sampling envelope exceeds SDK time by about 5–8 ms at p50, including control messages and counter reads. Background activity and sampler CPU are included. Small PUT CPU comparisons are especially sensitive to this overhead. No host-level trace or cross-host claim is made.

Replay with Python 3.10+ from the repository root. For a new run dispatch native.yml with suite=server and use its downloaded artifact directory, run ID and commit instead.

```bash
python3 -B lab/commit_cost.py server docs/server/raw.jsonl --run 52412012611 \
  --commit 027d20343e045bd34c4c4c156a106a2a323be530 | diff - docs/server/summary.md
```

[Sync, disk and scheduling costs](../arm-stability/storage.md) · [Release assessment](../arm-stability/release.md)
