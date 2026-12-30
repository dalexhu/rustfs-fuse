# Empty draft stability and 5 MiB multipart scheduling

[中文](README.zh-CN.md) · [Tables](fuse.md) · [Samples](fuse.jsonl.gz) · [Client hashes](clients.sha256) · [Metadata sync](storage.md)

## W16 missed the per-round gate

The ARM64 client matches the [previous build](../arm-trim/README.md). Each of five rounds started a single-node cluster and a separate safety cluster. Real FUSE truncated an existing 4 KiB file to zero with Btrfs staging. Three warmups and 60 measured samples per method rotated through all six orders. Linked and early take the same empty-file path. Pool runs draft and sending journal syncs on the existing blocking pool. Checks cover zero payload downloaded, three directory barriers, empty publication and readback.

- Four rounds stayed within +10% for total p95. Round three reached +9.79%. Round five rose from 32.32 to 37.74 ms (+16.77%) and fsync rose from 23.30 to 27.48 ms (+17.93%). Across 300 pairs the changes were +2.29% and +3.14%. Pool won 126 complete saves. Pooling cannot erase a failed round.
- Round one open p95 increased 23.24%. In round five the pool edit at total p95 spent 8.23 ms opening and 29.48 ms syncing, including 8.72 ms preparing and 15.26 ms in PUT. The same-path early control also reached 28.23 ms at sync p95. These measurements cannot isolate the blocking pool as the cause.
- Resampling contiguous blocks of six paired trials within rounds with replacement preserved order balance. Across 2,000 draws with seed 42 the central 95% of pool vs linked fsync p95 changes ranged from −5.04% to +20.21%. This measures local sample sensitivity. Keep the existing path and pair client preparation with server syncs on the same PUT on dedicated storage next.

## W17 fixed 5 MiB uploads

A local ARM64 Linux VM hosted four RustFS nodes with four tmpfs drives each through A. Each fresh cluster ran three warmup pairs and 30 measured pairs in alternating order. Edit one byte in 64 MiB through FUSE from open to close. Full readback and pending upload checks follow outside the timer. Both variants retain a clean draft and recheck authorization and version. Cold download is 64 MiB, hits download no payload, each edit uploads 5 MiB and copies 59 MiB.

Park admits both clean copies and the dirty upload together. Slots changes scheduling only for a 5 MiB upload between two clean ranges. Start both copies and admit the dirty upload after the first success. On an initial failure wait for the peer before returning the error. Record results in part order and retain conditional completion. Tested offsets in the first block produce only two parts and keep identical scheduling as a control. Proxy concurrency uses millisecond intervals excluding touching endpoints.

All 78 three-part pairs reduced peak requests from three to two. The 12 remaining pairs stayed at two. Total p95 increased 13.71%, 13.06% and 16.19% by round. Pooled median CPU rose 3.33% and median aggregate RX+TX fell only 0.02%. Three-part median paired CPU differences were −31.66, −9.86 and +39.45 ms. All three rounds missed budget. Leave the cap off. Node traffic counts both ends of internal transfers and client traffic.

### Independent EOF experiment

[Tables](tail.md) · [Samples](tail.jsonl.gz) · [Separate build hashes](tail.sha256)

Two new clusters with a rebuilt client tested 30 paired offsets per round within the final 5 MiB, excluded from mixed offsets above. End anchoring requires a same-length edit of 32–64 MiB in multiples of 8 MiB with all changes inside one block in the final 5 MiB. Other offsets retain the existing plan. On the test object the first 59 MiB form one clean copy and the last 5 MiB form the uploaded part. Payload is unchanged and hit requests fall from 13 to 12.

Median CPU fell 6.04% and 7.90% across rounds. Total p95 changed +7.62% and −9.49%, within budget in each round. Across 60 pairs median CPU fell from 548.88 to 504.12 ms (−8.15%), RX+TX from 227.57 to 225.58 MiB (−0.88%), fsync p95 by 4.85% and total p95 by 5.13%. Only 28 complete edits won, median total rose from 206.15 to 208.12 ms and open p95 rose 24.13%. Keep end anchoring as a narrow candidate. Results do not generalize to arbitrary random writes.

Each round injected rejection, lost replies and process death during copy, upload, completion and abort. All 36 capped and 24 end-anchored cases passed. Checks covered remote versions, journal state, offline export and cleanup by upload ID. All 15 expected orphans were cleared while preserving unrelated uploads for the same key. Default whole PUT is unchanged. W16 remains unstable. Physical D2, native x86_64, multipart server costs on persistent volumes and full candidate acceptance remain outside this run.

## Replay and reproduction

The first block replays archived measurements. The second needs the [local lab setup](../w17/arm.en.md), Linux ARM64, FUSE and strace. In a fresh checkout place the alpha.2 reference and release builds with lab-timing and lab-multipart under dist/meta/packages as base, w16 and w17 respectively. Place base and w17 under dist/tail/packages. Mixed offsets used a build before the EOF strategy was added. EOF trials used the final build with a separate manifest. Fresh trials can select both strategies with the final build. W17 uses the round directories created by W16. Keep archived measurements for offline replay.

```sh
python3 -B lab/arm_meta.py | diff - docs/arm-meta/fuse.md
python3 -B lab/arm_xl.py | diff - docs/arm-meta/xl.md
python3 -B lab/arm_tail.py | diff - docs/arm-meta/tail.md
python3 -B lab/arm_meta_test.py
```

```sh
set -e
for suite in w16 meta w17 rotate tail; do
  bash lab/arm_meta.sh "$suite"
done
```

After packing mixed round two, an edit to an active script caused an unintended extra invocation to overwrite its temporary console log. It exited before measurement and cleaned its isolated resources. The archive retains all 66 original samples, 12 fault outcomes and cleanup checks for that round. The runner now refuses to overwrite logs.
