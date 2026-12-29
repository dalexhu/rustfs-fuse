# W17 · First-write journal durability

[中文](dsync.zh-CN.md) · [Prior run](wave.en.md) · [Paired cells and journal stages](dsync-matched.md) · [All measurements](dsync.md) · [Samples](dsync.jsonl) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52426388367) · [Repeated trials](stability.en.md)

**6/6 passed on 2026-12-29 UTC.** Proxy round 1 moved from +10.564% to +8.889% against each run's PUT control. Its 512.305 ms p95 was 5.227 ms inside the limit. Proxy round 2 reached +2.282%. Direct A reached −3.914% and −9.077%. N1 passed both rounds. All 648 saves including warmups passed content and pending-upload checks. The six environments cleaned up. Local replay matched both the native table and sample file byte for byte.

On proxy round 1, combined first-journal p95 decreased from 10.001 to 2.437 ms versus same-run wave. But wave also passed (+9.269% vs PUT). Total p95 improved just 0.348% against wave and the actual rank 29 save spent 509.690 ms in fsync. Journal p95 increased on A round 2 from 1.690 to 3.002 ms. The measurements support keeping this opt-in until replicated, especially on separate physical hosts.

Each one-byte edit of a 64 MiB object still uploaded 5 MiB and copied 59 MiB on the server. Client upload decreased 92.19% versus PUT with 9–10 requests instead of 4. This does not measure server-side amplification.

The lab-multipart dsync mode uses O_DSYNC for the first Editing record of an existing eligible lab key. The temporary write includes data and required length metadata. Rename and directory sync still finish before the first draft mutation. Later checkpoints, source and destination conditions, and wave recovery limits remain unchanged. A failure still blocks editing.

Both wave and dsync record serialization, opening and durable writing as Temp, then rename and directory sync as Install. Combined percentiles use the sum per edit. These traces are inside pwrite. PUT is the uninstrumented budget control. Three persistent mounts rotate through all six orders over 36 saves per method and cell, discarding six warmups. Rank 29 covers pwrite through fsync and excludes initial open, download and close. The native build predates the [local write fixes](../write-regression.en.md). D1 shares one host and tmpfs. D2 remains pending.

Repeat with suite dsync. Add --require-budget to enforce the gate.

```bash
python3 -B lab/sparse_cost.py dsync docs/w17/dsync.jsonl --run 52426388367 \
  --commit b56a32368cbe343304aa07793960ac5fbb48568f | diff - docs/w17/dsync.md
python3 -B lab/edit_check.py | diff - docs/w17/dsync-matched.md
```
