# RustFS conditional writes and storage latency

[中文](storage.zh-CN.md) · [Client trials](README.md) · [Replay](replay.md) · [Samples](samples.jsonl.gz)

## Method

One ARM64 Docker host ran the pinned [lab/s3.sh](../../lab/s3.sh) image in five fresh layouts per round, reversing order in round two. Boto3 issued If-Match PUTs without FUSE or local drafts. The four-node lab proxy pinned requests to A. Timing covers the SDK, transport and server response. Seeding, full GET verification and stale-tag 412 checks are outside the timer. Three warmups and 30 measured requests per policy yielded 660 replacements. Alternate SDK defaults and explicit SHA-256. Different SDKs preclude estimating FUSE overhead by subtracting these times from Rust client latency.

N1 truncates 4 KiB to zero. Four nodes replace a 1 MiB object after a one-byte change. Compare media within the same topology and workload. RustFS rejected multiple Docker volumes on one underlying device as separate local drives. The initial four-volumes-per-node attempt provided no measurements. Keep that check and compare one drive per node. All volumes share the local host.

## Results

Default SDK path in ms. CPU is the median of summed server container CPU time.

|Layout|Storage|PUT p95 rounds 1 / 2|CPU rounds 1 / 2|
|---|---|---:|---:|
|single, one node|Btrfs|23.85 / 8.28|2.65 / 1.37|
|ram, one node|tmpfs|2.23 / 1.26|1.62 / 0.98|
|volumes, four nodes × one drive|Btrfs|27.19 / 35.51|20.18 / 16.86|
|ram4, four nodes × one drive|tmpfs|11.10 / 10.15|15.74 / 13.50|
|memory, four nodes × four drives|tmpfs|12.46 / 9.89|20.86 / 19.52|

- Block writes appeared in every one of 240 measured Btrfs windows and none of 360 tmpfs windows. Default single-node empty PUTs had median writes of 16 KiB in each round. Four-node 1 MiB PUTs had about 2.08 MiB. Counter windows slightly exceed the timed request and may include background writeback. They cannot establish physical persistence.
- The slowest single-node request in round one took 237.77 ms with only 4.12 ms of server CPU. Four-node Btrfs with an explicit checksum peaked at 228.19 ms. Neither spike repeated at that scale in round two. Storage placement clearly affects tails. These measurements cannot separate journal flushes, device queueing and VM scheduling.
- Increasing tmpfs drives from one to four per node raised median server CPU about 33% and 45% with mixed p95 effects. Explicit checksums were slower in one four-node Btrfs round and faster in the other. The evidence cannot attribute the jitter to hashing.

Next, correlate RustFS writes, syncs, metadata commits and device wait per request on independent devices. Tmpfs is an experimental control only.
