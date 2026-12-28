# W17 · Bounded parallel multipart copy

[中文](parallel.zh-CN.md) · [Serial experiment](client.en.md) · [Measurements](parallel.md) · [Samples](parallel.jsonl) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52404806181) · [Adaptive concurrency](adaptive.en.md)

**Keep parallel copy experimental.** All six route-round combinations reached four simultaneous copies. Total p95 fell 11.58–16.19% compared with serial copy. Compared with PUT, N1 improved 36.44% and 26.33%. A regressed 15.76% and 8.39%, and proxy regressed 11.56% and 3.99%. Both cluster routes exceeded 10% in round one. The workflow correctly failed the comparison step. Shorter copy latency alone did not bring cluster saves within budget across both rounds.

All 594 saves (540 measured, 54 warmups) passed byte comparison and cleanup checks. Both multipart methods used 81 HTTP requests per save versus 70 for PUT. Upload volume fell 87.5% and client payload fell 43.75% compared with PUT. Parallel execution changed neither count.

## Implementation and failure behavior

The lab build accepts `RUSTFS_FUSE_LAB_COPY=w17` for serial execution and `w17-parallel` for batches of up to four parts. Both require the original loopback, bucket and key restrictions and `--features lab-multipart`. Ordinary builds exclude the feature. For 64 MiB with one dirty part, the client issues two batches of four. It still downloads 64 MiB and uploads 8 MiB. Seven conditional ranges copy 56 MiB inside RustFS. Dirty uploads can allocate up to four additional 8 MiB buffers per batch.

Each batch polls independent requests concurrently and waits for all local futures to finish before processing results. The client checkpoints the successful prefix in part-number order, with the same journal schema. An error prevents later batches and completion. Only a known, owned upload is eligible for abort. A timeout cannot establish the server's state. An ambiguous completion retains the draft and intent without PUT fallback. Physical I/O cost, multi-host behavior and full crash recovery remain unverified.

A deterministic test forces reversed completion order and injects part and checkpoint errors. The combined Linux ARM64 smoke test on D1 via proxy also rejected part six with HTTP 412. It checked the five recorded ETags, aborted state, full offline export, unchanged object and empty pending-upload list. The fault was injected by the proxy. The native runs separately check first-batch conflict, lost completion response, consecutive edits, boundaries, short tails and resize fallback.

## Measurement

Commit `93ff7ea9d915af1ded5afbbc3cb78d02f0772651` uses the original W16 checks to isolate the scheduler change. Each route uses one hosted Linux x86_64 VM for both rounds. D1 runs four nodes on that VM. Each round measures the released alpha.2 PUT, serial and parallel lab paths on identical edits. After three warmups per method, each of the six orders occurs five times. The p95 is observation 29 of 30 sorted times. Total covers open through close. Each save is independently read back and checked for pending uploads.

The table reports median and p95 milliseconds. Copy means serial. The last two percentages compare parallel total p95 against serial and PUT, respectively. The 10% limit uses PUT. Peak copies counts overlapping clean copy intervals in Nginx millisecond access logs, excluding touching endpoints. It does not measure server threads or concurrent disk operations.

## Reproduction

Use the [workflow instructions](client.en.md#reproduction) with a ref containing this change. Omit `--report-only` for the live performance gate.

```sh
python3 -B lab/w17_client_test.py
python3 -B lab/w17_client_check.py docs/w17/parallel.jsonl --parallel --report-only --run 52404806181 --commit 93ff7ea9d915af1ded5afbbc3cb78d02f0772651 | diff - docs/w17/parallel.md
```
