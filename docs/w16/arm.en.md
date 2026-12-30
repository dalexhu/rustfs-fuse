# W16 · Linux ARM64 · First journal and directory sync

[中文](arm.zh-CN.md) · [Replay](arm.md) · [Samples](arm.jsonl.gz)

## First trial

Four of the five new misses in the [previous x86_64 trial](barrier.en.md) fell within +10% on the Linux ARM64 worker writable layer. The control was rebuilt locally from the v0.2.0-alpha.2 tag. Native qualification remains open. Cell identifies the historical round only. Each configuration ran once per storage layout.

- N1 empty 1 MiB and rewrite 4 KiB total p95 changed by −27.04% and −13.93% versus alpha.2. Empty 4 KiB remained at +10.20%. In its rank-29 save PUT took 25.36 of 47.83 ms. Sending and retirement directory sync together took 9.16 ms. Initial directory sync p95 fell from 3.31 to 1.81 ms versus concurrent buffered, while first temporary journal p95 rose from 4.01 to 7.75 ms.
- A byte edit on 1 MiB and rewrite 4 KiB changed by −22.36% and −43.29%. For the byte edit the first journal fell from 2.58 to 1.95 ms and directory sync from 3.56 to 1.10 ms. First directory sync p95 improved over concurrent buffered in all five cells, temporary journal p95 in only two.

## Method and limits

The lab-timing linked policy creates an unnamed Editing file on the staging filesystem with O_TMPFILE, writes the private record and calls fdatasync. Truncating opens still overlap authorization. Installation uses linkat from the process's own descriptor, refuses to replace existing intents and calls fsync on the parent. Sending retains temporary file replacement by atomic rename. All three directory barriers, conditional writes and [retirement recovery limits](retire.en.md) remain. This trial requires Linux support for linking unnamed files and access to /proc/self/fd. Unsupported setups fail the experiment. Regular builds remain unchanged.

Rotate alpha.2, buffered and linked with three warmups and 30 measured saves per method and cell. Milliseconds show rank 29 independently per column. Check content and requests per save. Test denied reads, shared descriptors, empty files, conflicts, capacity, metadata and offline export after a crash on N1 and direct single-host D1. The first shell driver returned a syntax error after all four logs and cleanup completed because it was edited during execution. Logs passed independent replay. The volume experiment used the corrected driver.

## Separate volume and extended sample

[Volume comparison](volume.md) · [Samples](volume.jsonl.gz) · [Extended trial](extended.md) · [Extended samples](extended.jsonl.gz)

With identical binaries, move temporary directories for all methods to a dedicated Docker Btrfs volume. Again only 4 KiB empty exceeded budget at +16.63%. PUT took 31.92 of 48.99 ms at total p95. For A byte the first journal p95 fell from 4.89 to 1.97 ms against buffered and first directory sync fell from 1.41 to 1.14 ms. The other four cells did not repeat the first directory sync improvement on the volume. Each layout had 495 saves and two safety runs on the same machine.

Retest N1 empty 4 KiB separately with three warmups and 120 measured saves per method per layout. At total rank 114, linked beat alpha.2 by 27.06% on the worker layer and 11.88% on the volume. Buffered also beat alpha.2 by 29.37% and 25.38%. Splitting each series into four consecutive blocks of 30 still showed a 91.51% regression in the second volume block. PUT took 50.99 of 99.74 ms at rank 29 there, including 49 ms upstream. Short-window regressions remain possible. Keep the experiment opt-in.

## Local reproduction

Local ARM64 comparison only. Requires Docker, Linux FUSE, Cargo, Git tags and an isolated lab. Build with the release profile. Only the last three lines are needed for archived replay. Fresh logs go to dist/arm. Preserve existing data before packing new runs with --pack.

```bash
docker build -t local/rff-m1:dev -f lab/Dockerfile lab
docker build -t local/rff-editor:dev -f lab/Dockerfile.editor lab
bash lab/arm_build.sh
bash lab/arm_latency.sh w16
bash lab/arm_latency.sh volume
bash lab/arm_latency.sh extended
python3 -B lab/arm_replay.py volume | diff - docs/w16/volume.md
python3 -B lab/arm_replay.py extended | diff - docs/w16/extended.md
python3 -B lab/arm_replay.py w16 | diff - docs/w16/arm.md
```

The replay table identifies the measured binary. After test additions and formatting, the build script succeeded in a separate checkout. The rebuilt lab SHA256 was `ad6a0aed7b684d661c00967f4edec01d3188a25cd86f8799b0779c70fb491178`. It differs from the timed package and was later measured in the [separate rebuild trial](../arm-confirm/README.md). The alpha.2 control matched.
