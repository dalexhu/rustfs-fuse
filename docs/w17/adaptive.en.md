# W17 · Adaptive multipart concurrency

[中文](adaptive.zh-CN.md) · [Fixed batches](parallel.en.md) · [Total and fsync times](adaptive.md) · [Window changes](windows.md) · [Samples](adaptive.jsonl) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52407923019) · [Commit selection](smart.en.md)

**First attempt.** Both proxy rounds exceeded the 10% limit versus PUT (+21.94%, +15.57%). They also trailed fixed batches by 4.98% and 7.97%. N1 (−0.90%, −11.36%) and A (+4.22%, +7.66%) met the PUT limit. The proxy's first four completions lowered the window to one during 57 of 60 measured adaptive saves. Multiple responses from the original burst could halve the limit before the smaller window could take effect.

## Revision · Wait for new feedback

[Second native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52409456529) · [New measurements](fresh.md) · [New decisions](fresh-windows.md) · [Samples](fresh.jsonl)

Revision `a57202610bc36cc5e7a44f5d312b196f107479e0` records the next unsent part number whenever the limit drops. Earlier requests still drain and checkpoint, but only copies admitted after that reduction can change the window again. An independent ARM64 smoke run with a 150 ms delay held the limit at two for the first four completions and then dropped to one on fresh feedback. The observed pending counts were 4, 3, 2, 2, 2, 1, 1, 1. The third and fourth completions therefore did not apply another decrease to the same burst.

**Keep the adaptive scheduler opt-in.** No measured proxy save reached a limit of one in its first four completions (0/60). Only three of 180 measured adaptive saves across all routes actually admitted more than four requests. Versus the paired fixed batches, adaptive total p95 ranged from −0.08% to +3.47% and fell in only one of six comparisons. Versus PUT, the two N1 rounds improved by 12.76% and 11.37%, A regressed by 11.49% and 5.24%, and proxy regressed by 12.15% and 7.00%. The revision failed the 10% gate on A and proxy in round one. The controller fixed repeated reductions without establishing a consistent latency advantage.

Both runs passed 594 content and cleanup checks each (540 measured saves and 54 warmups). All 396 adaptive traces including warmups replayed successfully. Each one-byte edit still downloaded 64 MiB and uploaded 8 MiB instead of 64 MiB. The 56 MiB of logical copy ranges and 81 requests were unchanged from fixed batches. The 87.5% upload savings came from multipart copy. Ordinary builds retain conditional PUT.

The benchmark uses new runners in each run. Compare each adaptive version with its own paired fixed and PUT controls. The two adaptive versions were not timed side by side. The remaining algorithm description applies to both versions except for the new feedback rule. The original smoke observations below describe the first attempt.

## Algorithm

The experiment requires `--features lab-multipart`, the [existing lab restrictions](client.en.md#scope-and-recovery) and `RUSTFS_FUSE_LAB_COPY=w17-adaptive`. The fixed control still uses `w17-parallel`. The adaptive scheduler starts each upload with a window of four parts. It refills available slots as requests finish. Fixed batches wait for all siblings. The comparison includes both refilling and changing the window.

- Only successful clean copies train the controller. It measures elapsed time from first polling a request through SDK completion, including local scheduling delays. A dirty part consumes a slot. At most four dirty upload buffers are active.
- Above 120 ms or twice the best clean copy time for this upload, halve the limit, rounding down to at least one. At or below 80 ms and at most 1.5 times the best, increase it by one up to six. Otherwise hold. These are experimental thresholds. No history carries over between objects.
- Lowering the limit stops admission until enough requests finish. A part or checkpoint error blocks new admission and drains outstanding futures before aborting an owned upload. Successful out-of-order ETags wait for a contiguous prefix. Completion still checks the base ETag. Unknown completion retains the draft without PUT fallback.
- The lab trace records zero-based part number, elapsed microseconds, resulting limit and active requests just before that completion. The checker replays each decision. Increased and reduced counts can overlap. Admitted above four counts saves with more than four outstanding requests. Peak copies measures overlapping clean copies observed by Nginx, excluding dirty uploads. A limit of six does not guarantee six concurrent copies.

## Validation

Test commit `a9b6ed9f3b502926eee59777f414b144dd022ab6` isolates W17 from the new W16 changes. The [previous design](parallel.en.md#measurement) supplies the same two rounds on each Linux x86_64 route. Each round rotates the released alpha.2 PUT, fixed four-part batches and adaptive scheduling across all six orders. Each method has three warmups and 30 timed saves. The last two percentages compare adaptive total p95 against fixed and PUT. The +10% gate uses PUT. All D1 nodes share one VM. The experiment cannot establish physical I/O cost or multi-host performance.

A separate local Linux ARM64 smoke run with both changes used a disposable D1 proxy and held clean-copy replies for 150 ms. The limit moved from four to two to one. Outstanding counts before successive completions were 4, 3, 2, 1, 1, 1, 1, 1. Byte comparison and pending upload checks passed. The smoke run also rejected part six and verified five ordered checkpoint entries, a complete offline draft and an unchanged remote object. Neither injection contributes to the native timings.

## Reproduction

Use the [native workflow](client.en.md#reproduction) on a ref containing this experiment. For a local delay injection use `W17_MODE=smoke` with the isolated W09 worker and the matching test binary. Omit `--report-only` to enforce the latency limit.

```sh
python3 -B lab/w17_client_test.py
python3 -B lab/w17_client_check.py docs/w17/adaptive.jsonl --adaptive --report-only --run 52407923019 --commit a9b6ed9f3b502926eee59777f414b144dd022ab6 | diff - docs/w17/adaptive.md
python3 -B lab/write_diagnostics.py windows docs/w17/adaptive.jsonl | diff - docs/w17/windows.md
python3 -B lab/w17_client_check.py docs/w17/fresh.jsonl --adaptive --feedback 2 --report-only --run 52409456529 --commit a57202610bc36cc5e7a44f5d312b196f107479e0 | diff - docs/w17/fresh.md
python3 -B lab/write_diagnostics.py windows docs/w17/fresh.jsonl --feedback 2 | diff - docs/w17/fresh-windows.md
```
