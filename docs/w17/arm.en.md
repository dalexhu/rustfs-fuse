# W17 · Linux ARM64 · Direct commits and network cost

[中文](arm.zh-CN.md) · [Replay](arm.md) · [Samples](arm.jsonl.gz)

**Direct fsync p95 fell 6.93% and 20.68% while retaining 5 MiB uploads.** Against concurrent bulk, wide reduced total p95 from 341.98 to 302.96 ms and from 284.44 to 270.25 ms. Second-round open p95 rose from 65.12 to 80.96 ms. The full-cycle gain does not extend consistently to open.

Four-node median CPU time fell 2.10% and 2.44%. Combined interface traffic fell from 387.44 and 387.64 MiB to 386.91 and 386.97 MiB, only about 0.14% and 0.17%. Each save avoided four conditional reads while downloading the same 64 MiB. Two rounds cannot establish a reliable network advantage.

Whole-object PUT used about 353.69 MiB of combined traffic, roughly 8.7% below bulk. Client upload rose from 5 to 64 MiB and peak process memory exceeded 100 MiB. Fsync was 3.00% slower then 6.73% faster than bulk. Keep the copy path experimental and avoid automatic switching.

## Method

Each round starts a fresh four-node RustFS cluster with 16 tmpfs volumes on one machine. Connect directly to A. Rotate three methods with three warmups and 30 measured saves each, 198 saves in all. Reopen a separate 64 MiB object per method, edit one byte, sync and close. Verify every byte via an independent endpoint and check pending uploads outside the timer.

- The [previous bulk strategy](bulk.en.md) reads two concurrent 8 MiB ranges per batch.
- Wide reads one 16 MiB range at a time, retaining the 16 MiB batch bound. Validate length, range and ETag on every response. Overlap full draft hashing with file sync within the serialized FUSE callback. Both and the remote guards must pass before installing Sending, uploading 5 MiB and copying 59 MiB.
- Whole shares wide reads and parallel preparation with conditional whole-object PUT. The alpha.2 digest identifies the worker setup only. No alpha.2 timing here.

Times are milliseconds. Take rank 29 for open, fsync and total independently. Sum CPU and interface counters per save across nodes before taking medians. RX+TX counts internal transfers at both ends. All 12 multipart fault cases passed per round. Six leftovers were cleaned by journal identity while preserving other same-key uploads. Physical disks and multi-host networking remain untested.

## Local reproduction

Local ARM64 comparison only. Requires Docker, Linux FUSE, Cargo, Git tags and an isolated lab. Build with the release profile. Only the last line is needed for archived replay. Fresh logs go to dist/arm. Preserve existing data before packing new runs with --pack.

```bash
docker build -t local/rff-m1:dev -f lab/Dockerfile lab
docker build -t local/rff-editor:dev -f lab/Dockerfile.editor lab
bash lab/arm_build.sh
bash lab/arm_latency.sh w17
python3 -B lab/arm_replay.py w17 | diff - docs/w17/arm.md
```

The replay table identifies the measured binary. After test additions and formatting, the build script succeeded in a separate checkout. The rebuilt lab SHA256 was `2cc9717761c361d5669119079e2b4658256995a6746e1abfe113c352836e58c9`. It differs from the timed package and was later measured in the [separate rebuild trial](../arm-confirm/README.md). The alpha.2 control matched.
