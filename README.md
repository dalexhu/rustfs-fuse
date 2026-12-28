# rustfs-fuse

An independent Rust project to mount an existing RustFS bucket as a local directory through the S3 API.

**M3 development for v0.1.0** · Linux can browse a mounted bucket. Reading file contents is still under development. This project is unaffiliated with the RustFS maintainers.

The first release targets read-only Linux mounts. An object called `reports/2026/data.csv` should appear at `<mountpoint>/reports/2026/data.csv`. Existing S3 clients keep using the same objects. The client needs no server changes or external metadata database.

## First release

- Browse nested directories, including paginated listings and empty directory markers.
- Read files sequentially and by offset using ranged S3 requests.
- Reject writes locally and make failures visible to applications.

The initial target is a single Linux host reading a stable dataset. Concurrent updates, full POSIX semantics and writable mounts are outside the v0.1.x scope.

See the [v0.1.x roadmap and release criteria (中文)](docs/roadmap.zh-CN.md).

## 中文简介

rustfs-fuse 计划通过标准 S3 API 将已有的 RustFS 桶挂载为本地目录。首版聚焦 Linux 只读访问，保留原始对象和路径。M3 已支持 Linux 目录浏览和属性查询，尚不支持通过挂载点读取文件内容。

[竞品技术调研](docs/research.zh-CN.md) · [架构设计](docs/architecture.zh-CN.md) · [v0.1.0 开发任务](docs/v0.1.0.zh-CN.md)

## M3 directory mount (Linux)

Use Rust 1.98.1, a C toolchain, CMake, FUSE 3, access to /dev/fuse and an empty directory. Set up the AWS SDK credential chain for a trusted endpoint with ListBucket and GetObject access. Replace the example endpoint and bucket. Keep the mount process running in the foreground.

```sh
mkdir -p "$HOME/rustfs-view"
cargo run --locked -- mount example-bucket "$HOME/rustfs-view" --endpoint https://storage.example.org --directories-only
```

From a second terminal, inspect the directory and unmount it.

```sh
ls -la "$HOME/rustfs-view"
find "$HOME/rustfs-view" -maxdepth 2
fusermount3 -u "$HOME/rustfs-view"
```

Each directory handle keeps a sorted snapshot of up to 50,000 children. A directory hides a file of the same name. File opens return EOPNOTSUPP in this mode. For an isolated test, build the lab image below and run `bash lab/s3.sh directory`. See [M3 validation](docs/m3.zh-CN.md).

## M2 local configuration check

With Rust 1.98.1, use an empty directory to check the CLI locally. The command does not load credentials, contact S3 or mount a filesystem. Omit credentials from the endpoint. Plain HTTP requires a loopback host and explicit opt-in.

```sh
mountpoint=$(mktemp -d)
cargo run --locked -- mount example-bucket "$mountpoint" --endpoint http://127.0.0.1:9000 --allow-http --check-config
rmdir "$mountpoint"
cargo test --locked --all-targets
```

## S3 preflight

With an existing AWS SDK credential profile or environment credentials for a **trusted** endpoint, use the following command to test bucket listing. Replace the example origin, region and bucket with your own. Never pass secrets in URLs or CLI arguments.

```sh
mountpoint=$(mktemp -d)
cargo run --locked -- mount example-bucket "$mountpoint" --endpoint https://storage.example.org --region us-east-1 --check-s3
rmdir "$mountpoint"
```

This invokes path-style ListObjectsV2 with a one-key limit. Success checks ListBucket permission only. For a disposable local test of GetObject, conditional ranges and credential rejection, build the lab image below and run `bash lab/s3.sh sdk`. The SDK lab uses a temporary bucket and separates the writer from the reader. See [M2 validation](docs/m2.zh-CN.md).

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
