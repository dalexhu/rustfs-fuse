# Experimental write regressions · 2026-12-29 UTC

[中文](write-regression.zh-CN.md) · [FUSE regression script](../lab/write_regression.py)

These local changes follow the native performance build. They are unreleased. Linux ARM64 containers ran real FUSE mounts against a disposable single-node RustFS bucket. The worker and client were ARM64. The two reference archives were checksum checked only. The baseline was the default build at 71c26d6. The two assertions were run independently so a failed scan could not mask the timeout.

| Check | Before | After |
|---|---|---|
| Delete while scanning 600 nested objects | 340 deleted, 260 left | 600 deleted, S3 list empty |
| Overwrite with 64 MiB at 5,000,000 bytes/s | ETIMEDOUT after 10.42 s, staging retained | fsync in 15.02 s, remote bytes matched |
| File and child with conflicting names | Generic error | Mount refused, offending key identified |

Directory offsets now reserve 1 and 2 for the dot entries and use monotonically allocated inode numbers plus two for the rest. Removing earlier entries cannot move the cursor. Enumeration follows inode order and is live. A later insertion can appear during a scan. The read-only snapshot implementation stays unchanged.

Only the conditional whole-object PUT deadline changes. Allow 10 seconds plus one second per started MiB, up to 74 seconds at the 64 MiB limit. A delayed failure may therefore block other requests longer. Keep the staging directory if an outcome is unknown. There is no automatic retry. The editor and recovery suites passed, including a lost reply, a delayed small PUT, conflicts and quota exhaustion.

Deletion stages the original object before the conditional delete. Files above 64 MiB can fail with EFBIG and insufficient staging space can cause ENOSPC. Write-mode mount diagnostics now quote invalid or conflicting keys. Redact them before sharing logs.

Candidate acceptance now runs these checks twice on the packaged binary. See [candidate steps](w11/README.md).

## Repeat on a disposable Linux x86_64 host

Use Docker with /dev/fuse, Rust, mc, gh and a clean dist/w16/N1-regression output path. The script uses the W16 package layout. The ARM64 run substituted a local ARM64 test image and skipped executing the x86_64 reference binary.

```bash
set -e
mkdir -p dist/packages
for tag in v0.1.0 v0.2.0-alpha.2; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
docker build --platform linux/amd64 -t local/rff-w89:dev - <lab/Dockerfile.validation
cargo build --locked --bin rustfs-fuse
cp target/debug/rustfs-fuse dist/packages/w16
export W16_DIGEST=$(sha256sum dist/packages/w16 | cut -d' ' -f1)
bash lab/w16.sh N1 regression smoke
```
