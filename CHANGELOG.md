# Changelog

## 0.1.0 (unreleased)

First Linux read-only candidate for RustFS. Mount one bucket with AWS SDK
credentials and a path-style endpoint. Browse paginated directories, inspect
attributes and read objects by offset with ETag-conditional requests.
Local configuration and remote listing checks are available without mounting.

Directories take precedence over same-name objects. Reopen stale files after
replacement. Writes, coherent snapshots across files, reliable mmap and
non-Linux mounts are outside this version. See README for operational limits.
