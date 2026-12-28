# W15 · Alpha.2 write amplification baseline

[简体中文](README.zh-CN.md) · [Plan](../v0.2.0-alpha.3.en.md) · [Measurements](summary.md) · [Compressed trial data](raw.jsonl.gz)

On 2026-12-28 UTC the [native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52397948701) measured the published [alpha.2 archive](../v0.2.0-alpha.2-release.en.md) against RustFS 1.1.0. All 12 jobs passed on attempt one. Each ran two rounds. The 37 operation/size combinations across three routes yielded 6,660 measured trials plus 666 warmups. All 7,326 independent byte comparisons passed. All 24 deployments confirmed cleanup. Each proxy round observed successful PUTs through all four backends.

## Where the bytes go

The following counts matched on N1, D1 fixed A and D1 proxy for an existing 64 MiB object. Counts exclude independent reads. A zero-byte PUT still counts as a request.

| Operation | D | U | S3 requests |
| --- | ---: | ---: | ---: |
| Open read/write and fsync without edits | 64 MiB | 0 | 66 |
| Truncate to zero | 64 MiB | 0 | 70 |
| Truncate and write 4 KiB | 64 MiB | 4 KiB | 70 |
| Truncate and replace all bytes | 64 MiB | 64 MiB | 70 |
| Edit one byte and fsync once or twice | 64 MiB | 64 MiB | 70 |

Prioritize W16. Truncating opens always fetched the old bytes. A 4 KiB replacement transferred 16,385 times the application payload. Avoiding the initial download could save 64 MiB per eligible save. W17 addresses a different cost. A one-byte edit still uploaded the entire object, but a second fsync alone caused no additional PUT. A 4 KiB Vim backup save downloaded 16 KiB and uploaded 8 KiB. A 4 KiB sed replacement downloaded and uploaded 8 KiB each. Neither editor case models a single in-place pwrite.

Median open-through-close time for a one-byte edit of 64 MiB in rounds one and two was 1,012.06 / 1,012.41 ms on N1, 1,359.43 / 1,329.62 ms on A and 1,361.51 / 1,361.99 ms via proxy. These are separate VM baselines, unsuitable for ranking routes.

## Measurement boundaries

- One hosted Linux x86_64 VM per route and workload group, two rounds per VM. Each round uses a unique bucket and new RustFS 1.1.0 deployment. N1 is standalone. A and proxy use D1 with four processes and one 16-drive tmpfs erasure set on one host. A uses fixed routing. The proxy must show at least two successful PUT backends. D2 awaits dedicated hosts. Different jobs can have different hardware, so compare times only within a job.
- Every trial uses a new key and a fresh unprivileged FUSE mount. Existing objects are seeded before mount because the write workspace loads its namespace on startup. Initial data is ASCII a with a final newline. The test measures operations from open through close and independently checks every byte over S3 after close before unmount and removal. Setup, mount, independent reads and cleanup bypass the operation timer. In D1 setup writes through B and verification reads through C.
- The counting proxy sees the mounted client only. D is object response body bytes on 206, U is PUT Content-Length, C is zero for alpha.2, L is bytes supplied to pwrite. Report U/L and (D+U)/L only for positive known L. HTTP includes protocol bytes. Calls are counted by status, method and key role. No automatic SDK or proxy retries on this write path. An unexpected status, byte mismatch, malformed sample or missing cleanup invalidates the run. Expected HEAD misses on editor scratch paths are recorded.
- For Vim and sed, report whole subprocess duration including startup. Do not infer application write bytes or syscall timing from editor output length. Vim uses backupcopy=no, writebackup, fsync and no swap. Both editors replace the leading a with b in a 4 KiB text file. The initial target and final target share a key, so target totals include both. Backup and temporary key requests are separate.
- Other cases use 4 KiB, 1 MiB and 64 MiB. The position for a single byte starts at 42 and advances by 7919 modulo size. The 4 KiB block uses the same sequence adjusted to fit. Scatter writes four bytes across quarters. Boundary straddles the 8 MiB part boundary in a 64 MiB object. Two syncs follow one byte write on the same descriptor. For empty, short and rewrite use O_TRUNC followed by zero bytes, 4 KiB or a full rewrite. Create writes the whole new object. Shrink halves length. Append writes one byte at EOF and grow extends by 4 KiB, both excluding 64 MiB to stay within the limit. Noop opens read/write, calls fsync and closes without modification.
- Each cell has three warmups followed by 30 measured trials. Report medians, nearest-rank p95 for each phase and per-sample total, peak sampled staging allocation at 2 ms intervals, and maximum process VmHWM. Short-lived allocations may be missed. Node counters are before/after snapshots in each round, ordered RX, TX, cgroup block read and write bytes. Missing cgroup counts are null. They include setup traffic for individual trials and independent verification. Shared namespaces, loopback and tmpfs limit interpretation. They do not measure physical disk amplification.
- This is an alpha.2 control. W16/W17 still need alternating control and candidate trials with identical inputs on the same host. A server-side copy experiment will need separate copy-range accounting and a validator for its request sequence. The current checker deliberately requires alpha.2 behavior.

## Repeat

Validate the packed evidence offline with Python 3.11+.
```bash
set -euo pipefail
python3 -B lab/w15_test.py
python3 -B lab/summarize_w15.py docs/w15/raw.jsonl.gz \
  --run 52397948701 --commit 8a6c0d6a202cf0f06023f79e67c24c850066d8ea | diff - docs/w15/summary.md
```

To exercise a disposable smoke run use the [W07 prerequisites](../w07/README.md), Python 3.11+, gh, Docker, mc, jq and a Linux Docker daemon with FUSE and amd64 support. Check that the Docker context points to an isolated lab. Start with empty dist/packages and a fresh output directory. Smoke runs cover one trial per cell in one group and cannot count towards native acceptance.
```bash
set -euo pipefail
mkdir -p dist/packages
for tag in v0.1.0 v0.2.0-alpha.2; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
docker build --platform linux/amd64 -t local/rff-w89:dev - <lab/Dockerfile.validation
bash lab/w15.sh N1 random smoke
```

For a full run, use a GitHub ref containing the W15 workflow and scripts as TEST_REF. Keep the raw logs private. The checked pack retains sample metrics and anonymous run IDs. The original hosted run executed the workload. The aggregate checker ran locally after download. The added workflow review step runs that same check for subsequent runs.
```bash
set -euo pipefail
gh workflow run native.yml --ref "$TEST_REF" -f suite=w15
# RUN_ID = ID of the new manual run
gh run watch "$RUN_ID" --exit-status
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w15.XXXXXXXX")
gh run download "$RUN_ID" --pattern 'N1-*' --pattern 'A-*' --pattern 'proxy-*' -D "$work/raw"
sha=$(gh run view "$RUN_ID" --json headSha --jq .headSha)
python3 -B lab/summarize_w15.py "$work/raw" --run "$RUN_ID" --commit "$sha" \
  --pack "$work/raw.jsonl.gz" >"$work/summary.md"
```
