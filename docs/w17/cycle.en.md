# W17 · Reopen, edit, sync and close

[中文](cycle.zh-CN.md) · [Persistent descriptor trials](stability.en.md) · [All phases](cycle.md) · [Server and fault matrix](cycle-cost.md) · [Samples](cycle.jsonl) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52437423036) · [Larger reads and orphan cleanup](bulk.en.md)

**5/6 cells passed. Keep lab-only.** The 594 saves include 54 warmups. All four D1 total p95 changes versus alpha.2 were between −1.97% and +4.07%. Open occupied about 64% of the proxy rank-29 saves and still downloads the entire object. N1 round 1 took 560.41 ms, +10.22% against alpha.2 and +10.89% against same-build PUT. At their respective total rank 29, fsync took 392.13 and 348.53 ms for dsync and PUT. Round 2 was 6.32% faster than PUT. The advantage was inconsistent.

Against same-build PUT, D1 median server CPU increased 34.17–36.75%, RX fell about 5.9% and TX rose about 27%. Prioritize further copy trials on constrained uplinks with spare server capacity. N1 block writes remained around 128 MiB. Dashes indicate zero D1 baseline block writes.

**72/72 fault cases matched expectations.** No false success. Every offline export matched the draft byte for byte. Lost completion responses and process death after completion left new data remotely. A competing write retained the external version. Death during copy or upload and rejected aborts left 18 pending uploads. The harness matched identities and explicitly aborted each one, leaving zero. Operators need a cleanup procedure before rollout.

## Measurement

Three mounted keys rotate through all six orders. Base is published alpha.2, put is the same lab binary forcing whole PUT, and dsync uses the minimal copy ranges, batch checkpoints and data-synchronous first intent. Each timed edit opens a fresh descriptor, stages the full 64 MiB, overwrites one byte, calls fsync and closes. That measures an in-place save. Application launch, mounting, backup and rename workloads are outside this timer. After each edit the harness independently compares the entire object and checks for pending uploads. Three warmups precede 30 measured observations per method, route and round. Gate on total rank 29 separately against each control. Either comparison above +10% fails the cell.

Traffic counts exclude independent verification. For one logical byte, D, U and C denote downloaded, uploaded and copied payload. PUT downloads and uploads 64 MiB. The copy path downloads 64 MiB, uploads 5 MiB and copies 59 MiB. Upload amplification falls from 67,108,864 to 5,242,880. Total client payload falls from 134,217,728 to 72,351,744 bytes (−46.09%). Wire overhead and attempts are separate. Stage peaks are sampled every 10 ms. VmHWM is the mount process high-water mark, cumulative across saves.

## Server scope

For each edit the host reads per-container cgroup CPU and block I/O and interface counters immediately before and after the worker timer. The enclosing span in the samples includes synchronization with the worker and counter reads. Setup, content verification and fault tests are outside the window. Aggregate nodes per sample, then take medians. CPU measures consumed time, not wall latency. Background traffic and sampling overhead can contribute. D1 uses eth0 on four containers with tmpfs on one host. RX and TX include gateway and peer traffic. N1 uses shared loopback, including the counting proxy. Never sum RX and TX as unique bytes or interpret a zero block delta on tmpfs as zero physical write cost. Physical disk amplification and D2 remain unverified.

## Failure boundaries

For each route and round, run twelve additional saves on 32 MiB originals. Inject one rejection, one lost response and one client SIGKILL at each of copy, upload, completion and abort. Part rejection uses a synthetic HTTP 412. Completion rejection writes a competing object before forwarding Complete so the service must enforce destination If-Match. Abort cases first reject a copy to trigger cleanup. Loss and kill occur after the targeted operation succeeds upstream and before forwarding its response. The proxy can return a gateway error on disconnect.

Check that fsync reports failure, the retained journal step matches, offline export matches the entire draft and the remote object is exactly the expected version. For each remaining upload, match both key and upload ID to the journal before explicit cleanup. Recheck the pending list. Labels in the table are pre-cleanup. No automatic replay. Process death does not cover server power loss or physical host rejoin.

Repeat with native.yml suite cycle. Add --require-budget to enforce both latency comparisons.

```bash
python3 -B lab/cycle_check.py docs/w17/cycle.jsonl --run 52437423036 \
  --commit bf1ffb0aa1287145ccfa76f0b624001311c36150 | diff - docs/w17/cycle.md
python3 -B lab/cycle_analysis.py | diff - docs/w17/cycle-cost.md
```
