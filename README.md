# rustfs-fuse

An independent Rust project to mount an existing RustFS bucket as a local directory through the S3 API.

**Planning v0.1.0** · No executable or release is available yet. This project is unaffiliated with the RustFS maintainers.

The first release targets read-only Linux mounts. An object called `reports/2026/data.csv` should appear at `<mountpoint>/reports/2026/data.csv`. Existing S3 clients keep using the same objects. The client needs no server changes or external metadata database.

## First release

- Browse nested directories, including paginated listings and empty directory markers.
- Read files sequentially and by offset using ranged S3 requests.
- Reject writes locally and make failures visible to applications.

The initial target is a single Linux host reading a stable dataset. Concurrent updates, full POSIX semantics and writable mounts are outside the v0.1.x scope.

See the [v0.1.x roadmap and release criteria (中文)](docs/roadmap.zh-CN.md).

## 中文简介

rustfs-fuse 计划通过标准 S3 API 将已有的 RustFS 桶挂载为本地目录。首版聚焦 Linux 只读访问，保留原始对象和路径。项目处于规划阶段，尚无可安装版本。

[竞品技术调研](docs/research.zh-CN.md) · [架构设计](docs/architecture.zh-CN.md) · [v0.1.0 开发任务](docs/v0.1.0.zh-CN.md)
