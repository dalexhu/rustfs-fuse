# W17 · Larger reads and orphan cleanup

[中文](bulk.zh-CN.md) · [Previous](cycle.en.md) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52439993289) · [Matrix](bulk.md) · [Analysis](bulk-cost.md) · [Samples](bulk.jsonl)

**6/6 complete edit cells passed both budgets. All 72 native fault cases matched expectations.** The 792 saves include 72 warmups. Average requests per save fell from 75.87 with dsync to 19.87. N1 total p95 was 977.66 and 907.10 ms, down 11.37% and 17.04% against concurrent alpha.2 and down 14.08% and 17.95% against PUT. Concurrent dsync also passed both rounds. Recurrence of the prior miss remains possible.

Against dsync, four-node median CPU time fell 37.22–39.94% and median combined interface volume fell 2.08–2.21%. Against same-build PUT, CPU time fell 16.53–21.45%, RX fell about 8.3%, TX remained about 24.7% higher and combined volume was 8.08–8.24% higher. Proxy total p95 fell 37.99–39.06%. Direct total p95 fell 11.00–17.78%, but direct fsync p95 rose 21.70–49.77%. Reopening accounts for most gains. Retest long-lived descriptors separately and keep this opt-in.

The native run left 18 pending uploads before cleanup. Preview each, abort, verify, then repeat for an absent result. Check remote contents and exported drafts after rejection, response loss and client termination. A separate [ARM64 isolated replay](cleanup.jsonl) exercised the final directory lock and export comparison across 36 fault cases. All nine leftovers were paired with a second same-key upload. Only the intended upload was aborted before separate teardown of the control. Eight independent tests cover races, invalid identities and incomplete inventories.

## Edits and costs

Enable lab-multipart and RFF_BATCH_READ=1 on the isolated endpoint. Stage objects of at least 8 MiB with up to two conditional 8 MiB reads per batch. Validate range, length and ETag per segment and discard failed staging. Regular reads retain the 1 MiB cap. Reopen a 64 MiB file, edit one byte, fsync and close. Independently verify the whole object. Like dsync, download 64 MiB, upload 5 MiB and copy 59 MiB. The read batch can now buffer 16 MiB.

Rotate alpha.2, forced PUT, dsync and bulk on the same host with three warmups and 30 measured saves per method per cell. Total p95 must stay within +10% of both alpha.2 and PUT. Follow the [previous counter scope](cycle.en.md). Sum nodes per save before taking medians. RX+TX counts interface work in both directions, counting internal transfers at both ends. N1 shares loopback. D1 uses four tmpfs nodes on one host. Neither measures a physical cluster.

## Orphaned uploads

Disposable buckets only. Stop the mount and export offline with the same lab build. Supply one inode and key in a trusted lab workspace. Default to inspection. Add --apply only after confirming the process has exited and the upload can be discarded. The tool refuses busy directories, mismatched digest or identity, uncertain completion and truncated inventories. Only parts or aborting are eligible. Match key and upload ID exactly and recheck after abort. Objects, drafts and journals stay intact. Absence in a list cannot prove completion. Trusted journals are required. Uploads with no recorded ID remain outside scope.

Select bulk in the native workflow. Add --require-budget to enforce both gates.

```bash
python3 -B lab/cycle_check.py docs/w17/bulk.jsonl --bulk \
  --run 52439993289 --commit 88b26a839703cac9b412f485293471627131d77c | diff - docs/w17/bulk.md
python3 -B lab/tail_analysis.py bulk | diff - docs/w17/bulk-cost.md
python3 -B lab/orphan_test.py
# W09 worker
python3 /lab/orphan.py "$stage" "$export_dir" "$inode" "$key"
python3 /lab/orphan.py "$stage" "$export_dir" "$inode" "$key" --apply
```
