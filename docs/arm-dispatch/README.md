# Empty drafts and interior 5 MiB writes

[中文](README.zh-CN.md) · [Tables](fuse.md) · [Samples](fuse.jsonl.gz) · [Client hashes](clients.sha256) · [RustFS node timing](storage.md)

## W16 cleared five rounds with an open-time tradeoff

[Previously](../arm-meta/README.md) pool sync p95 rose 17.93% versus linked in round five. This trial rotates linked, pool and ahead in the same build. Each round used a fresh single node, Btrfs staging and real Linux ARM64 FUSE to truncate an existing 4 KiB file to zero. Each method had three warmups and 60 measurements with all orders every six comparisons. A separate cluster per round covered authorization, races, quota, interruption and recovery.

After remote open checks, ahead persists an unnamed Sending record for the empty object alongside installation of Editing. Open waits for preparation. Failure falls back to fresh preparation at commit. A draft change discards the speculative record. Commit compares the complete intent and waits for draft sync and remote checks before linking to .next, replacing the record atomically and syncing the directory. Existing .next entries cannot be overwritten. Trials check use of the prepared record, three directory barriers, zero payload download and final contents. Truncations followed by nonempty writes pay for unused preparation. Their performance remains unmeasured.

| Reference | Round five sync p95 change | Pooled sync p95 change | Pooled total p95 change | Total wins |
|---|---:|---:|---:|---:|
| linked | +4.72% | +5.13% | −0.63% | 128/300 |
| pool | −1.75% | −0.58% | −5.25% | 143/300 |

Versus linked, the largest round regressions were 7.23% for sync and 3.31% for total p95. Round five sync p95 was 17.65, 18.81 and 18.48 ms for linked, pool and ahead. Even the control failed to reproduce the earlier magnitude, so causality remains uncertain. Round five open p95 rose 47.42% versus pool and fell 10.12% versus linked. Resampling paired blocks of six within rounds with seed 42 and 2,000 draws yielded a central 95% sync p95 change range of −4.42% to +13.48% versus linked. Keep ahead experimental and defaults unchanged.

## W17 interior edits

Four local RustFS nodes each had four tmpfs drives through A. Each fresh cluster ran three warmup pairs and 30 measured edits in alternating order. Split 64 MiB into eight 8 MiB blocks. Draw five measured offsets per interior block from its final 3 MiB using 2026 plus the sample index as seed. Repeat the same offsets in all three rounds. This isolates one-byte changes that shift the existing 5 MiB window. It does not represent all random writes.

Park ends the upload immediately after the changed byte. Interior rounds that endpoint up to a MiB boundary and shifts the start equally. Require coverage of every edit and at least 5 MiB of clean data on each side. Both plans send two copies and one upload. Proxy observations record both actual copy ranges. Cold reads download 64 MiB and hits download no payload. Both upload 5 MiB, copy 59 MiB and make 13 requests on hits. Verify all bytes outside the timer. CPU sums four container counters. RX+TX counts both ends and includes client traffic.

Total p95 changed +0.40%, −7.03% and +4.42% by round. Across 90 pairs median RX+TX fell from 227.55 to 226.04 MiB (−0.66%). Median paired savings were about 1.5 MiB in each round. Median CPU fell from 446.04 to 443.78 ms (−0.51%) but p95 rose from 494.03 to 503.87 ms. Sync and total p95 increased 0.20% and 0.43%. Keep this as a traffic experiment. There is no evidence of consistent encoding savings.

Three rounds injected rejection, lost replies and client termination during copy, upload, completion and abort. All 36 cases passed including remote state, offline export and journal checks. Cleanup matched nine expected orphans by upload ID. Default PUT remains unchanged. Physical multi-host, persistent multipart storage and native x86_64 validation remain outstanding for alpha.3.

## Replay and reproduction

The first block replays archived measurements. Run the second in a fresh checkout with the [local setup](../w17/arm.en.md), Linux ARM64, FUSE and strace. Place the alpha.2 reference and release builds with lab-timing and lab-multipart under dist/run/packages as base, w16 and w17 respectively. W16 creates the directories reused for W17. Keep archived measurements separate.

```sh
python3 -B lab/arm_dispatch.py | diff - docs/arm-dispatch/fuse.md
python3 -B lab/arm_prepare.py | diff - docs/arm-dispatch/prepare.md
python3 -B lab/arm_dispatch_test.py
```

```sh
set -e
for suite in w16 io w17; do
  bash lab/arm_dispatch.sh "$suite"
done
bash lab/arm_payload.sh
```
