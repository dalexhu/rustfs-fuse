# W16 · Preparing the journal during remote checks

[中文](pipeline.zh-CN.md) · [Prior nine misses](journal.en.md) · [Matched cells](matched.md) · [Complete results](pipeline.md) · [Samples](pipeline.jsonl.gz) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52420830305) · [Confirmation cleanup](retire.en.md)

**Eight of the prior nine cells cleared the threshold in the full rerun.** The 4 KiB short write through the proxy in round 2 remained above budget (+13.64% versus alpha.2). Five new misses brought the total to 6/72. All affected files were at most 1 MiB. Across all cells, median paired changes in p95 versus the serial control were −8.29% for preparation plus intent, −3.68% for fsync and −2.40% for total. The full gate failed despite successful content and traffic checks on 7,128 saves and six safety cycles.

For the remaining proxy miss, PUT consumed 19.2 ms of the 45.1 ms observation at total rank 29. The worst new miss on A (+222.92%, short write over 1 MiB) spent 207.9 ms of 242.2 ms finishing local cleanup. The slowest observation in that cell spent 394.3 ms opening the file. These samples point to different stages. The data do not establish a single cause.

## Small-file follow-up

[Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52423526206) · [48 cells](small.md) · [Matched to original journal run](small-matched.md) · [Samples](small.jsonl.gz)

For files up to 1 MiB, the eager mode overlaps preparation of a private Editing record with truncation checks. Only a successful check can install that record. For regular opens the client issues one conditional read alongside the read-only guards. It can transfer a body on a rejected open, but never stages or exposes those bytes until all checks pass. The follow-up includes 4 KiB and 1 MiB only. It omits all 24 large-file cells including one of the original nine misses. Use suite=small to repeat. The w16 suite retains the full pipeline matrix.

All eight original small-file misses cleared in this follow-up, including the proxy short write in round 2 (−40.24% vs alpha.2). Six other cells exceeded 10% (two per route). The 4 KiB rewrite on A in round 2 exceeded the limit in both pipeline and eager runs. Median paired p95 changes versus the same-build serial control were −8.55% for open, −23.34% for preparation plus intent, −6.35% for fsync and −8.10% overall. All 4,752 saves and six safety cycles passed correctness checks. The 6/48 performance result failed the gate. Both native tables and decompressed sample files matched local replay.

**Keep both modes experimental.** The two matrices cannot be spliced into a single release result. The original misses moved around and the controls also varied substantially. Prioritize the recurring A rewrite and separate directory sync from remote PUT and guard timings on a fixed host before changing the default.

## Change and safeguards

The experiment uses explicit file sync. For same-key writes it overlaps read-only namespace and object checks with draft sync, reading, hashing and writing a private, exclusively created temporary Sending record. The durable Editing record remains authoritative. Only after both sides succeed can the client rename the new record, sync the directory and issue the conditional mutation. Dropping an unused preparation attempts to remove only its own temporary file. The acknowledgement and final directory barriers remain. Rename stays serial.

When an existing draft must be populated, up to four conditional 1 MiB reads can run together. All use the original ETag. The client checks the exact range and length, writes at the original offset and discards the incomplete stage on failure. The number of successful requests and bytes is unchanged. Qualifying truncations still skip the old body. This is gated by lab-timing and RFF_SYNC_TRACE=pipeline.

## Interpreting the data

Each of 72 cells rotates published alpha.2, serial control and the candidate, with three warmups and 30 timed saves per variant. The 10% gate uses end-to-end nearest-rank p95 against alpha.2 in the same cell. The matched report compares pass/fail by route, operation, round and size. Each experiment has its own runner and alpha.2 control. A cleared cell is an observation, not proof of a permanent fix. New misses count against the same gate.

Open, preparation plus intent, fsync and total deltas are relative to the same-build serial control. Part of the intent now falls within preparation, so sum both intervals per save before calculating p95. Do not compare isolated intent times between versions. Phase summaries use medians of cell deltas. ARM64 Linux tests exercised abandoned preparation, collision with an existing temporary record, conflict, offline recovery and large-file byte edits. Process termination does not simulate power loss.

Use the [live matrix instructions](README.md) to repeat. Replay from the repository root. Omit --report-only to enforce the performance gate.

```bash
python3 -B lab/summarize_w16.py docs/w16/pipeline.jsonl.gz --pipeline --report-only \
  --run 52420830305 --commit 8a5f3ea60bf69358789a0289cc5bc4a89b537bfc | diff - docs/w16/pipeline.md
python3 -B lab/pipeline_check.py docs/w16/journal.jsonl.gz docs/w16/pipeline.jsonl.gz | diff - docs/w16/matched.md
python3 -B lab/summarize_w16.py docs/w16/small.jsonl.gz --small --report-only \
  --run 52423526206 --commit fba266e5e60dec09ab2d462a129461e526192751 | diff - docs/w16/small.md
python3 -B lab/pipeline_check.py docs/w16/journal.jsonl.gz docs/w16/small.jsonl.gz --small | diff - docs/w16/small-matched.md
```
