# W16 / W17 local transfer experiments

[中文](README.zh-CN.md) · [Replay](replay.md) · [Samples](samples.jsonl.gz) · [Binary SHA256](SHA256SUMS)

Real FUSE mounts in Linux ARM64 Docker with disposable RustFS clusters. N1 is a single node. A targets one node of a four-node cluster with 16 tmpfs drives on one host. Each policy has three warmups and 30 measured edits in alternating order. The p95 is rank 29. Timing runs were staggered to avoid contention. Following the [rebuild trials](../arm-confirm/README.md), compare policies within each lab binary. The harness verifies alpha.2 but does not time it here. Default builds and release status are unchanged.

## W17 repeated edits

After a successful commit the trial keeps one clean image in memory per mount for objects of 8–64 MiB. The copy counts toward fsync. Before staging again, check key, strong ETag, length, metadata and tags, then require GET authorization through a conditional probe. Only 304 permits reuse. An ignored condition falls back to full conditional staging. Conflicts and denied access fail closed. The complete local draft, full digest and recovery journal remain. Cold opens, misses after switching objects and remounts still download the full object. Workloads that rotate across many files may see little benefit.

|Round|Open p95|Fsync p95|Cycle p95|Server CPU|Server RX+TX|
|---|---:|---:|---:|---:|---:|
|1|−66.18%|+12.57%|−11.46%|−18.60%|−41.65%|
|2|−87.07%|−20.74%|−35.17%|−22.02%|−41.66%|

Each edit reopens a 64 MiB object, changes one byte, syncs and closes, followed by separate full verification. Reuse won 56 of 60 paired cycles. A hit substitutes one 304 for eight range reads, saving 64 MiB per edit versus bulk while retaining 5 MiB uploaded and 59 MiB copied. Measured edits saved 3.75 GiB of client downloads. Median aggregate interface traffic fell from about 387 to 226 MiB, counting both ends of internal transfers. CPU is the median four-node total. Client peak RSS rose from about 49 to 105 MiB. The added memory is separate from staging disk quota. Fsync tails varied, so keep this opt-in.

Both rounds checked ESTALE on same-length external replacement and EACCES on a denied probe with no usable stale draft. Another 24 cases exercised rejection, response loss and process termination during copy, upload, completion and abort. Those tests used separate objects and did not exercise every failure following a cache hit.

## W16 conditional PUT

The trial encodes the Sending journal SHA-256 in Base64 and supplies it as the SDK checksum. The linked control uses the SDK default. Both keep one conditional PUT, full verification and three directory barriers. The upstream column measures proxy upstream response time in ms for the same request ranked 29th by PUT latency. It includes transport and cannot distinguish RustFS encoding from storage time.

Only 3/10 PUT tails improved. A 4 KiB rewrites improved by 9.30% on the container layer and 6.22% on Btrfs, but end-to-end p95 rose by 4.18% and 5.00%. Btrfs N1 4 KiB writes from empty regressed 21.89% in PUT and 19.87% overall. Two cycles crossed the +10% comparison threshold against linked. Keep the default checksum path. Inspect upstream storage latency before changing client hashing again. Both Btrfs safety runs passed access denial, conflict, quota and crash recovery checks.

## Reproduce

Replay offline from the repository root. The second block runs fresh trials in a separate checkout with the [local prerequisites](../w17/arm.en.md) and /dev/fuse. Each test flag also requires the loopback test endpoint and lab bucket. The optional timing dependency uses the existing locked Smithy version. The packer checks the recorded binary hashes and refuses to replace archived results. Local ARM64 evidence does not qualify native x86_64 or multiple physical hosts.

```sh
python3 -B lab/arm_transfer.py | diff - docs/arm-transfer/replay.md
python3 -B lab/arm_transfer_test.py
```

```sh
bash lab/arm_build.sh
mkdir -p dist/transfer/packages
cp dist/arm/packages/base dist/arm/packages/w16 dist/arm/packages/w17 dist/transfer/packages/
bash lab/arm_transfer.sh hash
bash lab/arm_transfer.sh reuse
bash lab/arm_transfer.sh volume
```
