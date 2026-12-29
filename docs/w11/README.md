# Alpha.2 release review

[简体中文](README.zh-CN.md) · [S3 races](../w08/README.md) · [Mounts](../w09/README.md) · [Faults and cost](../w10/README.md)

Linux x86_64 only. This revision changes validation and packaging. Client write semantics are unchanged from alpha.1. Use read-only mounts by default. Test explicit experimental writes only on disposable unversioned RustFS 1.1.0 buckets with plain objects up to 64 MiB and one writer per file. Editing one byte can transfer the entire object twice. Rename across keys is non-atomic. N1 is standalone. D1 runs four processes on one host via node A or a proxy. D2 across hosts is unverified.

Stop writers and preserve private staging before upgrading. Follow the [mount example](../../README.md) using the extracted binary. Check fsync and close errors. On failure preserve drafts and export with the matching recover command before switching back to the read-only v0.1.0 binary. Verify S3 contents independently. Rollback cannot undo remote writes.

## Acceptance

Run Native validation with suite `candidate` on the clean review commit. A single package feeds four parallel jobs: writes, faults, bench and regression. Each repeats its entire lane twice on fresh resources. Compare timings only within a job. Require green Linux CI and all jobs including review. Preserve the exact archive, SHA256SUMS and source commit. Never rebuild for publication.

The version comes from `Cargo.toml`. Raise it there and in `Cargo.lock` before a new candidate. The workflow refuses a version that is already tagged. The regression job runs the [directory scan and slow upload checks](../write-regression.en.md) against the packaged binary on N1. Published alpha.2 predates it and fails it, so review alpha.2 with the scripts at its own tag.

Download all artifacts from a single attempt and run from that checkout using the independently recorded digest.

```sh
gh run download "$RUN_ID" -D dist/review
python3 lab/check_w11.py dist/review "$(git rev-parse HEAD)" "$DIGEST"
```

After publication verify the tag points to that commit, dispatch `native.yml` on that version tag with suite `published` and digest set to the reviewed SHA256. Download to a fresh directory and repeat the check. Record a separate report. Keep v0.1.0 as the stable release.
