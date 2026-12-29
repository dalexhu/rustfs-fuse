# W16 · Ordinary-build gate

[简体中文](ordinary.zh-CN.md) · [W16](README.md) · [Alpha.3 plan](../v0.2.0-alpha.3.en.md) · [Checker](../../lab/w16_gate.py)

**PASS on native x86_64, 2026-12-28.** [Run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52450008866) · [Table](ordinary.md) · [Data](ordinary.jsonl.gz). The rules below were committed before the run and not changed afterwards. Earlier verdicts stand and are not re-decided under them.

- The twin passed, with a p95 bound of +3.4%. The p95 bound of the ordinary build is −42.8%, and its median bound is −48.1% or lower on every route.
- Large truncating saves pull that average down. Among the 24 cells at 4 KiB and 1 MiB, the p95 estimate is lower than alpha.2 in 23.
- The exception is N1 empty at 1 MiB, +52.8% with p = 0.13. Its median is 39.6% lower, and the twin also shows +41.7% in that cell. This is not evidence of a regression, nor proof that the tail is unchanged.
- One-byte edits of 64 MiB show no meaningful change, as expected.
- All six safety rounds and both N1 regressions passed. All 24 timed environments confirmed cleanup.

The run used commit `a4126659aec4efd9cac9faea80d000c780dcc9d2` and executable SHA-256 `a13c5593e6f63775bbaad0d9133e6fbb865b7b95043d83ecbc4f5aec915eb6ac`. It covers one VM per job. Physical multi-host D2 and the final candidate package remain untested.

## Why it changed

The old rule compared the p95 of 30 saves in each of 72 cells and failed if any cell exceeded +10%. When neighbouring alpha.2 saves from past runs are compared with each other, two identical builds still exceed the limit in 9.4 cells on average, and none of 1,000 simulated runs passed. The old rule therefore cannot tell a regression from noise. Recent rounds also measured lab builds with timing enabled, not the ordinary build intended for release.

## What is measured

- The program under test is a release build with no lab features. The run is rejected if the binary contains a lab switch name or prints timing records.
- Every repetition runs three variants: alpha.2, alpha.2 again (the twin) and the ordinary build. All six orders rotate.
- Three routes, four operations and three sizes give 36 cells. Each cell has two rounds of 6 warmups and 120 measured saves.
- Content checks, request counts, the seven safety checks and cleanup are unchanged. Any mismatch rejects the whole data set. N1 also runs the directory-deletion and slow-upload regressions.

## Rules

The measure is total time from open to close. Each cell takes the ratio to alpha.2 within each round, then the geometric mean of both rounds. Rounds are never pooled.

| Verdict | Condition |
|---|---|
| FAIL | Any cell has sufficient evidence that its median or p95 is more than 10% slower. One-sided paired permutation tests, 5% false-alarm rate across all 72 tests |
| PASS | No FAIL, the 95% upper bound of the geometric mean p95 ratio over all 36 cells is at most +10%, and so is the bound of the geometric mean median ratio on each route |
| INCONCLUSIVE | Neither a regression nor compliance was shown |
| INVALID | The twin did not itself reach PASS. The environment is too noisy, so the ordinary result is ignored |

The report must mark every cell whose estimate exceeds +10% without sufficient evidence.

A FAIL cannot be overturned by rerunning the same commit. Change the code or establish the cause first. INCONCLUSIVE and INVALID allow one rerun per commit, and both results must be published. Changing the rules requires a new review and applies only to data collected afterwards.

## What it can and cannot detect

| Injected change, 60 trials | PASS | FAIL | INCONCLUSIVE |
|---|---|---|---|
| identical builds | 60 | 0 | 0 |
| 20% faster everywhere | 60 | 0 | 0 |
| 10% slower everywhere | 0 | 0 | 60 |
| 25% slower in one cell | 2 | 58 | 0 |
| 10% of saves doubled on route A | 0 | 58 | 2 |
| 10% of saves tripled in one cell | 34 | 26 | 0 |

Calibration treats neighbouring alpha.2 saves from past native runs as identical builds, draws two runs per cell, resamples them to full size and injects a known change. Resampling reuses the same saves, so treat these rates as estimates.

**Known weakness:** a long tail confined to one cell and a small share of its saves is missed more than half the time, 34 of 60 trials above. Inspect the marked cells by hand for this.

A partial local rehearsal on ARM64 covered N1 and A at 4 KiB and 1 MiB, 16 of the 36 cells, with four jobs in parallel. The verdict was **INVALID** because the p95 bound of the twin reached +10.3%. It only shows that the driver and checker work and is not release evidence. The rules were not adjusted afterwards.

## Running it

Use a ref that contains this workflow. The native run uses GitHub-hosted x86_64 machines.

```bash
gh workflow run native.yml --ref "$TEST_REF" -f suite=ordinary
```

Download all 15 job artifacts and w16-binary to check the result offline. Exit code 0 is PASS, 2 FAIL, 3 INCONCLUSIVE and 4 INVALID.

```bash
python3 -B lab/w16_gate_test.py
python3 -B lab/w16_calibrate.py
python3 -B lab/w16_gate.py "$work/raw" --run "$RUN_ID" --commit "$sha" --pack "$work/ordinary.jsonl.gz"
```
