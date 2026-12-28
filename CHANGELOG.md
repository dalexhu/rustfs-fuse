# Changelog

## 0.2.0-alpha.2

- Add native Linux x86_64 validation for conditional writes, editor saves, failure recovery, rollback and write amplification on isolated RustFS 1.1.0. [Scope](docs/w11/README.md)
- 增加原生 Linux x86_64 隔离环境验证，覆盖 RustFS 1.1.0 条件写、编辑器保存、故障恢复、回退和写放大。[范围](docs/w11/README.zh-CN.md)

## [0.2.0-alpha.1](https://github.com/dalexhu/rustfs-fuse/releases/tag/v0.2.0-alpha.1) (2026-12-28, prerelease)

- Add opt-in Linux editor saves, offset writes, truncation and conditional same-directory replacement for small plain objects.
- Add a private staging journal and offline export or read-only S3 comparison with `recover`.
- Refuse versioned or unverifiable buckets in write mode and reject detected unsupported object metadata. Experimental write mounts require GetBucketVersioning and GetObjectTagging.
- Limit writes to one writer per file and 64 MiB per object. Cross-key rename is non-atomic. See the [upgrade and rollback guide](docs/w05/README.md) before testing.

## [0.1.0](https://github.com/dalexhu/rustfs-fuse/releases/tag/v0.1.0) (2026-12-28)

First Linux read-only release for RustFS. Mount one bucket with AWS SDK
credentials and a path-style endpoint. Browse paginated directories, inspect
attributes and read objects by offset with ETag-conditional requests.
Local configuration and remote listing checks are available without mounting.

Directories take precedence over same-name objects. Reopen stale files after
replacement. Writes, coherent snapshots across files, reliable mmap and
non-Linux mounts are outside this version. See README for operational limits.
