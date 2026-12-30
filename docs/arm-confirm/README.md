# W16 / W17 rebuild confirmation and independent controls

[中文](README.zh-CN.md) · [Replay](replay.md) · [Rebuild SHA256](SHA256SUMS) · [Factor trial SHA256](CROSS.sha256)

Local Linux ARM64 Docker with real FUSE mounts and an alpha.2 control built from the tag. N1 uses one node. A targets one fixed node of a four-node, 16-tmpfs-drive cluster on one host. Times are in ms. Compare within each fresh cluster. Defaults remain unchanged and the lab binaries are unpublished. Keep alpha.3 on hold pending native x86_64 and physical multi-host validation.

## W16

The five [original workloads](../w16/arm.en.md) retain all three directory syncs. Each cell uses three policies with three warmups and 30 measured saves each. Total p95 change for linked versus local alpha.2 covers N1 writes from empty at 1 MiB and 4 KiB, a 4 KiB rewrite, and A edits of one byte in 1 MiB and a 4 KiB rewrite.

|Stage|N1 1 MiB|N1 4 KiB|N1 rewrite|A byte|A rewrite|
|---|---:|---:|---:|---:|---:|
|[Worker layer](w16.jsonl.gz)|−29.04%|−36.96%|−20.73%|−25.62%|−37.00%|
|[Btrfs volume](volume.jsonl.gz)|−45.23%|−21.66%|−27.66%|−32.14%|−24.73%|

Against buffered in the same run, the first journal p95 fell in all ten cells, the first directory sync in eight and total p95 in only four. On Btrfs the N1 1 MiB write and A 4 KiB rewrite took 20.69% and 10.97% longer. The N1 4 KiB write had first directory p95 of 1.60 and retirement directory p95 of 22.83. Phase percentiles can come from different requests and cannot be added.

The [extended 4 KiB write](extended.jsonl.gz) used 120 measured edits per policy per layout after three warmups. Rank 114 of 120 fell 34.90% on the layer and 10.56% on Btrfs versus alpha.2. All eight consecutive 30-edit blocks (rank 29) were below the control. On Btrfs linked took 32.83 versus 29.53 for buffered (+11.17%). PUT took 23.38 and directory syncs 4.05 in that linked save. Keep the barriers and inspect upstream PUT variability before attributing the tail to the first journal.

## W17

The [rebuild](w17.jsonl.gz) follows the [original protocol](../w17/arm.en.md). Each edit opens a fresh descriptor on a 64 MiB object, writes a byte, syncs, closes and verifies all bytes. Each of two rounds has three warmups and 30 measured edits per policy. Relative to bulk, wide raised fsync p95 by 2.06% and 5.94%. Second-round total p95 rose from 529.96 to 585.57. Median aggregate server CPU rose 22.77% and 23.75% while median combined RX+TX fell just 0.136% and 0.102%. Whole PUT saved roughly 8.7% in traffic but raised client uploads from 5 to 64 MiB and fsync p95 by 23.11% and 12.22%. The original speedup did not repeat consistently.

### [Independent controls](cross.jsonl.gz)

A separate lab-multipart build varies two factors on the same 64 MiB workload. Bulk reads two concurrent 8 MiB ranges, synchronizes the draft and then hashes it. Parallel overlaps sync and hashing only. Read16 changes reads only to one 16 MiB range at a time. Wide combines both. Every mode uploads 5 MiB and copies 59 MiB. Four fewer GETs leave the download at 64 MiB. A rotating four-order schedule shifts two positions between rounds so each mode occupies each position 15 times across the 60 measured offsets per mode (30 per round, repeated offsets).

Each W17 round also exercises rejection, response loss and process death at copy, upload, completion and abort. The rebuild uses wide for faults, the factor trial uses parallel. Three expected remnants per round are matched to journals and removed while preserving a same-key decoy. The replay reports phase and total p95, median CPU and interface totals across the four servers, and median paired timing differences in ms. Interface sums count traffic at both ends of internal transfers. They include protocol overhead and cannot isolate inter-node payloads.

Parallel versus bulk changed fsync p95 by −6.88% and +10.98%, and total p95 by +0.95% and +11.12%. Read16 versus bulk saved 0.14% and 0.10% of traffic but raised total p95 by 16.11% and 26.55%. At fixed 16 MiB reads, overlapping sync and hashing reduced fsync p95 by 4.57% and 9.40%, yet wide still took 5.12% and 20.66% longer overall than bulk. Keep bulk as the lab reference. Investigate avoiding unchanged downloads before changing the range size again. Two rounds do not establish causality for open-time variation when only sync changes.

## Reproduction

From the repository root, replay the five archived datasets offline. The first four use the exact rebuild binaries recorded in the original reports at ec7cb36. The separate cross trial uses the same base and a new client. For a fresh cross experiment use an isolated Linux ARM64 Docker setup with /dev/fuse and the [original lab prerequisites](../w17/arm.en.md). Run the last three commands in a fresh checkout containing the cross changes. Keep new logs separate. Packing checks the recorded binary hashes and refuses to overwrite archives.

```sh
python3 -B lab/arm_confirm.py | diff - docs/arm-confirm/replay.md
python3 -B lab/arm_confirm_test.py

bash lab/arm_build.sh
mkdir -p dist/cross/packages && cp dist/arm/packages/base dist/arm/packages/w17 dist/cross/packages/
bash lab/arm_latency.sh cross
```
