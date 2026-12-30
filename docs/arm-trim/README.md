# Local ARM64 validation · empty drafts and aligned parts

[中文](README.zh-CN.md) · [Tables](fuse.md) · [Samples](fuse.jsonl.gz) · [Server analysis](storage.md) · [Client hashes](clients.sha256) · [Previous release review](../arm-stability/release.md)

## W16 single node

[Previously](../arm-stability/README.md) the +12.95% sync difference occurred on identical empty-file branches within one binary. Keep linked and early as same-path controls. The pool experiment requires a loopback lab mount, an existing small object truncated to zero and linked mode. Schedule draft fdatasync and private Sending preparation as separate jobs on the existing Tokio blocking pool alongside remote checks. This avoids spawning a thread per save. Wait for all jobs and require success before installing Sending. Directory barriers, conditional PUT and recovery stay intact.

Each round used a fresh local ARM64 Linux Docker cluster, Btrfs staging volume and real FUSE truncation of an existing 4 KiB file. Each method had three warmups and 60 measured edits with all orders represented in every six consecutive pairs of comparisons. Verify zero payload downloaded, empty publication, three directory barriers and readback. Three additional clusters tested permissions, replacement, deletion, quota, open descriptors and interrupted recovery.

- Relative to linked, pool changed fsync p95 by −17.46%, +5.88% and +4.60%. Complete saves changed by −13.54%, +7.23% and +8.46%. Both stayed within +10% in every round. Pooled fsync fell from 20.92 to 19.72 ms, complete saves from 29.26 to 26.69 ms, preparation from 6.00 to 5.51 ms and PUT from 11.70 to 11.57 ms. Stage percentiles cannot be added.
- Pool won 80/180 paired saves. Resampling blocks of six consecutive matched trials within each round 2,000 times with replacement and seed 42 gave a central 95% range of −17.46% to +7.16% for the sync p95 change and −15.58% to +35.81% for the same-path early control. This checks sensitivity to the local sample. The candidate cleared the budget here. The evidence cannot establish a consistent speedup or attribute the original difference to thread creation alone.

## W17 distributed writes

Four nodes with four tmpfs drives each shared one host. Each round used three warmups and 30 alternating pairs through A. Edit one byte in 64 MiB, open through close, then read back every byte outside the timer and check pending uploads. Both clients retain one clean draft and revalidate authorization and version. Cold download is 64 MiB and hits download no payload. Park uploads 5 MiB and copies 59 MiB. Aligned uploads 8 MiB and copies 56 MiB. Alignment applies only when changes fit one block. Conditional publication remains mandatory.

Pooled median CPU across nodes fell from 463.00 to 460.82 ms (−0.47%) with round changes of −0.15%, +1.72% and −0.62%. Aggregate RX+TX fell from 226.05 to 224.49 MiB (−0.69%). This counts both ends of internal transfers and client traffic. It cannot measure unique wire bytes or persistence. Complete edit p95 rose 3.09% and fsync rose 3.53%. Peak process RSS rose from 41.38 to 43.72 MiB.

In the final block (12 pairs) requests fell from 13 to 12 and median CPU from 502.28 to 483.32 ms, but median total time rose from 195.24 to 203.63 ms. Other offsets (78 pairs) cost slightly more CPU. Given the additional 3 MiB uploaded and inconsistent CPU gains, keep 5 MiB as the lab baseline. The default whole PUT remains unchanged.

The first three builds used the misspelled RFF_window_TRACE for an inactive diagnostic flag. After restoring RFF_WINDOW_TRACE, a rebuilt client ran 30 independent pairs in the confirm row, excluded from pooling. Traffic fell 0.66%, CPU fell 0.59% and total p95 rose 5.22%. All 48 fault cases across four runs passed, covering rejection, lost responses and client termination during copy, upload, completion and abort. Cleanup matched all 12 expected orphan uploads to journal entries and preserved unrelated uploads for the same key.

Both experiments remain disabled by default. Native x86_64, physical D2, power loss and full candidate acceptance are outside this run. Keep alpha.3 on hold.

## Replay and reproduction

The first block verifies archived samples offline. For fresh trials in the second block use a clean checkout, the [local lab setup](../w17/arm.en.md), ARM64 Linux, FUSE and strace. Place the alpha.2 reference, lab-timing and lab-multipart release executables in dist/trim/packages as base, w16 and w17 respectively. Place base and the final w17 in dist/confirm/packages. Fresh runs can use the corrected binary in both locations. Archived hashes identify the original runs only. Save new measurements separately.

```sh
python3 -B lab/arm_trim.py | diff - docs/arm-trim/fuse.md
python3 -B lab/arm_roles.py | diff - docs/arm-trim/roles.md
python3 -B lab/arm_trim_test.py
```

```sh
set -e
bash lab/arm_trim.sh
bash lab/arm_trim.sh --confirm
mkdir -p dist/costs
for n in 1 2; do
  RFF_ROLES=1 bash lab/cluster.sh single N1 storage "$n" costs >"dist/costs/single-$n.log" 2>&1
  RFF_ROLES=1 bash lab/cluster.sh volumes A storage "$n" costs >"dist/costs/volumes-$n.log" 2>&1
done
```
