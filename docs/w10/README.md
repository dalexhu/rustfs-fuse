# W10 · Write recovery and one-byte edits

[简体中文](README.zh-CN.md) · [Plan](../v0.2.0-alpha.2.en.md) · [W09](../w09/README.md)

The tests used the published [alpha.1 Linux x86_64 package](../v0.2.0-alpha.1-release.en.md) and RustFS 1.1.0 on 2026-12-28 UTC. The client binary is unchanged. The new code exercises failure paths and measures the existing write model. The two native jobs ran on separate disposable GitHub-hosted VMs. All performance comparisons below use the same VM.

## What a one-byte change costs

[Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52391494166) · [Results](bench.md) · [Raw samples](bench.jsonl) · [Environment](bench.txt)

A one-byte edit to a 64 MiB object transferred 64 MiB in each direction. The median time from open through fsync was 769 ms on one node, 1,223 ms via fixed node A and 1,226 ms via the proxy. These are medians of the per-sample sums, excluding close and validation. The median local write was below 1 ms in all nine groups. The large costs occur when fetching and committing the entire object. These data do not establish a meaningful speed difference between the two clustered routes.

| Object | N1 fsync p95 | D1 fixed A | D1 proxy |
| --- | ---: | ---: | ---: |
| 4 KiB | 10.05 ms | 41.78 ms | 47.66 ms |
| 1 MiB | 19.15 ms | 56.14 ms | 47.77 ms |
| 64 MiB | 421.92 ms | 509.05 ms | 483.52 ms |

Each group has three warmups followed by 30 measured edits. All 297 byte comparisons passed, with zero failed samples and 270 measurements. The [summary](../../lab/summarize_w10.py) uses medians, nearest-rank p95 and maxima for sampled staging allocation and process RSS high-water marks. Request and HTTP totals cover the client-facing counting proxy. Independent verification GETs and intra-cluster replication are outside those totals. D1 used four processes with 16 tmpfs drives, one erasure set and four parity shards. N1 used standalone storage. Neither configuration represents production hardware.

## Faults and recovery

[Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52392057551) · [Results](faults.md) · [Raw observations](faults.jsonl) · [Environment and triggers](faults.txt)

Restart tests used four processes with one retained Docker volume each, one erasure set and two parity shards. The W08 gate ran 360 cross-node races on a separate cluster of the same layout before mounting. For the fault run each node was identified by run label, volume and container ID. Only this run's C and D nodes were stopped. The script restarted the same containers and removed the temporary volumes after testing.

- **Lost acknowledgement.** Disconnecting before forwarding a PUT and dropping its successful response both returned errors to the caller. Only the second case committed bytes. Offline export preserved the draft in both cases. Online comparison distinguished the original object from matching bytes. Never infer the absence of a commit from an fsync error.
- **Local failures.** A full 2 MiB tmpfs triggered ENOSPC. Removing the write policy triggered EACCES. Neither published a partial edit. Killing the mount after a confirmed fsync preserved the new contents on remount.
- **Rename.** After the destination committed, the proxy either killed the client before source deletion or overwrote the source externally. The destination stayed readable. The original or external source survived, and the exported intent remained in cleanup.
- **Node outages.** After staging through D, the harness stopped D or both C and D, switched the fixed local endpoint to A and issued a separate S3 PUT before fsync. With three live nodes, both writes succeeded. With two, the independent PUT returned 503 and fsync failed. The old object remained readable after rejoin and the draft was exportable. The test proxy controls this switch. The client still uses one endpoint.

All 27 native scenarios passed. Across the three one-node restarts, all four endpoints returned the expected bytes within 0.783 s. After restarting two nodes the maximum was 6.903 s. The independent PUT returned ServiceUnavailable in each two-node outage.

The matrix has nine cases with three repetitions. PUT counters cover the mount proxy only. The witness PUT and fixture writes are separate. Offline and online recovery produced identical draft bytes in all 21 cases with pending records and sent no mutating requests. Each rejoin also rechecked the earlier outage keys. For outages, timing starts at the restart request. First means the first matching endpoint, which may be a surviving node. All means the first sweep with four matching GETs, with a 300 s acceptance limit. Other rows measure the readback sweep after the session ends. Matching reads do not certify physical repair or survival of an entire host failure. Multi-host D2 and production durability remain unverified.

### After a failed save

Stop editing and keep the staging directory. Once the mount has exited, follow the [recovery procedure](../w04/README.md) to export offline to a fresh path, then run a read-only comparison against the exact original endpoint and bucket with a different export directory. Compare the draft and remote hashes. If they differ, preserve both and restore under a fresh key only after review. Matching bytes alone cannot identify which request wrote them.

## Repeat

Use a disposable x86_64 Docker host with the [W06](../w06/README.md) and [W07](../w07/README.md) prerequisites. The non-root FUSE worker needs /dev/fuse, SYS_ADMIN and a container AppArmor exception. Use only the generated lab resources. The faults suite stops its own nodes and changes its own temporary account permissions. On a trusted revision containing W10, the manual Native validation workflow offers baseline, bench and faults. To run from a clean checkout with an empty dist/packages directory use the following commands.

```bash
set -euo pipefail
docker build --platform linux/amd64 -t local/rff-w89:dev - < lab/Dockerfile.validation
for tag in v0.2.0-alpha.1 v0.1.0; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
bash lab/w10.sh bench
bash lab/w10.sh faults
```

Each invocation writes to its own dist/w10.* directory. A failed run exits nonzero. The following commands check the recorded data without Docker.

```bash
set -euo pipefail
python3 lab/summarize_w10.py docs/w10/bench.jsonl | diff - docs/w10/bench.md
python3 lab/check_w10_faults.py docs/w10/faults.jsonl | diff - docs/w10/faults.md
```

[Local W04 regression](w04.txt) · [Local W09 regression](w09.txt) · [Local fault run](local.txt). Local tests used emulated amd64 userspace on ARM64. For W04, a temporary copy of the launcher selected the amd64 validation image and the downloaded executable. Local timings are excluded from the native results.
