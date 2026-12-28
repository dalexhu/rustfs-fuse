# rustfs-fuse

An independent Rust project to mount an existing RustFS bucket as a local directory through the S3 API.

**M1 experiments for v0.1.0** · No S3 mount executable or release is available yet. This project is unaffiliated with the RustFS maintainers.

The first release targets read-only Linux mounts. An object called `reports/2026/data.csv` should appear at `<mountpoint>/reports/2026/data.csv`. Existing S3 clients keep using the same objects. The client needs no server changes or external metadata database.

## First release

- Browse nested directories, including paginated listings and empty directory markers.
- Read files sequentially and by offset using ranged S3 requests.
- Reject writes locally and make failures visible to applications.

The initial target is a single Linux host reading a stable dataset. Concurrent updates, full POSIX semantics and writable mounts are outside the v0.1.x scope.

See the [v0.1.x roadmap and release criteria (中文)](docs/roadmap.zh-CN.md).

## 中文简介

rustfs-fuse 计划通过标准 S3 API 将已有的 RustFS 桶挂载为本地目录。首版聚焦 Linux 只读访问，保留原始对象和路径。项目处于 M1 技术验证阶段，尚无可安装版本。

[竞品技术调研](docs/research.zh-CN.md) · [架构设计](docs/architecture.zh-CN.md) · [v0.1.0 开发任务](docs/v0.1.0.zh-CN.md)

## M1 development checks

Run from the repository root with Docker on a local Linux engine supporting /dev/fuse and SYS_ADMIN. The S3 lab also requires Bash, curl, OpenSSL and MinIO Client (mc). Use an isolated development machine.

```sh
docker build -t local/rff-m1:dev lab
bash lab/s3.sh smoke
bash lab/fuse.sh
```

The first test creates and removes a temporary RustFS instance. The second mounts an in-memory fixture as a non-root user. See [M1 技术验证记录](docs/m1.zh-CN.md) for results and limitations.

### Reproduce the T05 benchmark

Build the lab image above, then run the command below with Python 3 on the host. Choose a new output directory. This generates a temporary dataset, mounts both clients repeatedly, and transfers hundreds of GiB over container loopback.

```sh
bash lab/s3.sh bench "$PWD/t05-$(date +%s)"
```

See the [test protocol, findings and limitations](docs/t05/README.md) and [five-run medians](docs/t05/summary.md). The benchmark does not measure rustfs-fuse itself.
