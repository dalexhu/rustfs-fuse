# W09 · Native FUSE saves on standalone and clustered RustFS

[简体中文](README.zh-CN.md) · [Plan](../v0.2.0-alpha.2.en.md) · [S3 gate](../w08/README.md) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52390309651) · [Linux CI](https://github.com/dalexhu/rustfs-fuse/actions/runs/52390310854)

## Scope and results

The [test workflow](../../.github/workflows/native.yml) ran the published Linux x86_64 alpha.1 binary against RustFS 1.1.0, with the published v0.1.0 binary for rollback. Both tarballs must match pinned SHA-256 values. The mount owner was unprivileged in a Debian 13 worker on a native GitHub-hosted Linux x86_64 VM. Each group started with a new bucket, account, network and storage. Dates are UTC, 2026-12-28.

| Group | Mount path | Result lines including cleanup |
| --- | --- | ---: |
| [N1](N1.log) | One node on loopback | 35 |
| [D1 direct](A.log) | Fixed route A, external writes via B, remount via D | 36 |
| [D1 proxy](proxy.log) | One proxy endpoint rotating across nodes, remount via D | 36 |

D1 uses four processes on one host and 16 volatile tmpfs drives in one erasure set. All four endpoints are read directly for byte comparisons. The test SDK disables retries. Each route has its own run ID. The pass counts include setup checks, unmount and resource cleanup. They are not counts of independent test cases.

- **Mount policy.** Omitting the mode or giving contradictory options fails before any request. Explicit read-only with write credentials rejects mutations. The audit proxy recorded zero mutating requests during read-only checks. Missing GetBucketVersioning permission, enabled versioning and suspended versioning each prevented a writable mount.
- **Editing.** Vim backupcopy yes/no, swap preservation and cleanup, sed -i with an old open handle, cp, truncation, sparse writes, empty files and unlink passed. Checks covered metadata, tags added after open, a second writer and Vim's visible failure on a protected destination.
- **Data.** Seed 42 generated 128 pwrite operations. Four fsync checkpoints compared the mount and remote bytes with a separate 65,536-byte reference buffer. A sparse 64 MiB file ending in an exclamation mark survived remount. A write past the limit failed with EFBIG and left the object intact. A separate 3 MiB staging quota test rejected partial publication. Boundary tests use 128 MiB of staging on both mounts.
- **Replacement.** The [observer](../../lab/rename_probe.py) reads both keys before forwarding the source DELETE. Before replacement they contain different bytes. At the observation point both contain the new bytes. After success only the destination remains. This demonstrates a non-atomic rename. The observer deliberately extends the overlap and cannot measure its usual duration.
- **Conflicts.** External overwrite and deletion caused ESTALE. Remote data stayed intact or absent as appropriate. A nonzero shutdown with retained drafts is expected in these cases. Offline export recovered local bytes, including the edit to the externally deleted object.
- **Rollback.** After write access was revoked, PUT returned 403. v0.1.0 read the unchanged baseline and the saved objects and rejected a new write. All groups checked for remaining mounts and removed the run's Docker resources.

Scope remains one writer per mount on an unversioned disposable bucket. The second S3 client deliberately creates conflicts. No separate-host D2, quorum loss, node restart or durability test was performed. W10 is the next failure and performance stage.

## Reproduce

Use an isolated native x86_64 runner with the [W06](../w06/README.md) and [W07](../w07/README.md) prerequisites. The worker gets /dev/fuse, SYS_ADMIN and an unconfined container AppArmor profile. Use the manual Native validation workflow on a trusted revision containing these changes, or run the following from a clean checkout with a fresh dist/packages directory.

```bash
set -euo pipefail
docker build --platform linux/amd64 -t local/rff-w89:dev - < lab/Dockerfile.validation
for tag in v0.2.0-alpha.1 v0.1.0; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
bash lab/validate_writes.sh
```

The script saves evidence in a new dist/write-tests.* directory. W08 must pass before the mount groups run. For an offline check of the selected native log lines run `python3 lab/check_w09.py docs/w09`. [Environment and gate](native.txt) and [local emulation checks](local.txt) are separate.
