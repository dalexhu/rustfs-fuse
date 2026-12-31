# rustfs-fuse

An independent Rust project to mount an existing RustFS bucket as a local directory through the S3 API.

**[v0.1.0 released](https://github.com/dalexhu/rustfs-fuse/releases/tag/v0.1.0)** · Browse directories and read objects through a Linux FUSE mount. This project is unaffiliated with the RustFS maintainers.

The first release targets read-only Linux mounts. An object called `reports/2026/data.csv` should appear at `<mountpoint>/reports/2026/data.csv`. Existing S3 clients keep using the same objects. The client needs no server changes or external metadata database.

## v0.2.0-alpha.2 · Linux x86_64

[Testing and rollback](docs/w11/README.md) · [测试与回退](docs/w11/README.zh-CN.md)

This candidate extends validation to four RustFS processes on one host. Writes still require explicit opt-in. Use a disposable unversioned bucket. Multi-host deployments remain unverified.

本候选版增加单机四进程 RustFS 验证。读写仍须显式开启，仅使用未启用版本控制的临时桶。跨主机部署尚未验证。

## v0.2.0-alpha.1 prerelease · experimental editor saves

[Compatibility, measurements, upgrade and rollback (中文)](docs/w05/README.md) · [Recovery](docs/w04/README.md)

Use an unversioned disposable bucket on standalone RustFS 1.1.0. Grant ListBucket and GetBucketVersioning on that bucket, plus GetObject, GetObjectTagging, PutObject and DeleteObject on its objects. A versioned, suspended or unverifiable bucket is refused in write mode. Use read-only mode on other deployments. The client does not detect cluster topology. A one-byte change to a 64 MiB file transfers 128 MiB of object data.

The [W02/W03 lab and verification report](docs/w02-w03/README.md) covers the Linux Rust prototype. Use only a disposable single-node RustFS bucket with plain objects and one writer. This mode can overwrite and delete objects. Interrupted edits can be exported for manual recovery. Cross-key rename is not atomic. The v0.1.0 release stays read-only.

For a source build, configure the SDK credentials for the disposable bucket and set `TEST_BUCKET` and `RUSTFS_ENDPOINT` (HTTPS). Choose an empty mountpoint and a new staging path in a trusted local directory.

```sh
work=$(mktemp -d "$HOME/rff-test.XXXXXXXX")
mkdir "$work/mnt"
target/release/rustfs-fuse mount "$TEST_BUCKET" "$work/mnt" \
  --endpoint "$RUSTFS_ENDPOINT" --experimental-read-write \
  --staging-dir "$work/stage" --staging-mib 256
```

Use `fusermount3 -u` on that mountpoint from another terminal. Inspect any remaining staging files before restarting. Files are limited to 64 MiB and rewritten in full.

### Recover interrupted edits

Keep the staging directory on persistent local storage. After the old mount has stopped, use fresh output directories. The first command is offline. The second compares against the original endpoint and bucket using read-only S3 requests.

```sh
target/release/rustfs-fuse recover --staging-dir "$work/stage" --export-dir "$work/offline"
target/release/rustfs-fuse recover --staging-dir "$work/stage" --export-dir "$work/checked" \
  --endpoint "$RUSTFS_ENDPOINT" --bucket "$TEST_BUCKET"
```

Inspect the numeric `.json`, `.status` and `.data` files before restoring a selected copy under a new name. A matching body alone does not prove that a particular upload succeeded. Recovery never replays writes or deletes. Keep the original staging files until verification is complete. See [W04 results and recovery instructions](docs/w04/README.md).

## First release

- Browse nested directories, including paginated listings and empty directory markers.
- Read files sequentially and by offset using ranged S3 requests.
- Reject writes locally and make failures visible to applications.

The initial target is a single Linux host reading a stable dataset. Concurrent updates, full POSIX semantics and writable mounts are outside the v0.1.x scope.

See the [v0.1.x roadmap and release criteria (中文)](docs/roadmap.zh-CN.md).

## 中文简介

rustfs-fuse 通过标准 S3 API 将已有的 RustFS 桶挂载为本地目录。首版聚焦 Linux 只读访问，保留原始对象和路径。已支持 Linux 目录浏览、属性查询、顺序读取和随机读取。[发布与复验](docs/t23.zh-CN.md) · [v0.1.1 规划](docs/v0.1.1.zh-CN.md)

[竞品技术调研](docs/research.zh-CN.md) · [架构设计](docs/architecture.zh-CN.md) · [v0.1.0 开发任务](docs/v0.1.0.zh-CN.md)

## Build or install on Linux

For a source build, install rustup, GCC, CMake, make and FUSE 3 (on Debian
13 use `sudo apt install build-essential cmake fuse3 ca-certificates`).
The checked-in toolchain file selects Rust 1.98.1.

```sh
cargo build --locked --release --bin rustfs-fuse
install -Dm755 target/release/rustfs-fuse "$HOME/.local/bin/rustfs-fuse"
```

For the stable **read-only v0.1.0**, download the Linux x86_64 GNU archive and SHA256SUMS from
[the release page](https://github.com/dalexhu/rustfs-fuse/releases/tag/v0.1.0) into the same directory.
Use a recent glibc system with FUSE 3 and CA
certificates. Debian 13 is the tested userspace. No kernel driver is bundled.

```sh
sha256sum -c SHA256SUMS &&
  tar -xzf rustfs-fuse-v0.1.0-linux-x86_64.tar.gz &&
  install -Dm755 rustfs-fuse-v0.1.0-linux-x86_64/rustfs-fuse "$HOME/.local/bin/rustfs-fuse"
```

## Reader permissions

Use a dedicated identity with this policy, replacing both bucket references.
Keep the bucket private. Grant write access only to a separate data producer.
Choose a configured AWS profile with `export AWS_PROFILE=rustfs-reader` or
supply environment credentials through a secret manager. Use a trusted HTTPS
origin. Do not put credentials in the URL, command line or repository.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::example-bucket"},
    {"Effect": "Allow", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::example-bucket/*"}
  ]
}
```

## Read-only mount (Linux)

Use a non-root account with access to /dev/fuse and an empty mountpoint. Replace the example endpoint and bucket. Keep the mount process running in the foreground.

```sh
mkdir -p "$HOME/rustfs-view"
"$HOME/.local/bin/rustfs-fuse" mount example-bucket "$HOME/rustfs-view" --endpoint https://storage.example.org --read-only
```

From a second terminal, inspect the directory and unmount it.

```sh
ls -la "$HOME/rustfs-view"
find "$HOME/rustfs-view" -maxdepth 2
# Replace with the path to a file in your bucket.
sha256sum "$HOME/rustfs-view/reports/2026/data.csv"
fusermount3 -u "$HOME/rustfs-view"
```

Each directory handle keeps a sorted snapshot of up to 50,000 children. A directory hides a file of the same name. Use `--directories-only` instead of `--read-only` to disable opening files. The two modes are mutually exclusive.

Each file open binds its length and quoted ETag. A conditional range read that detects a changed or deleted object fails with ESTALE. Close and reopen to refresh. An old handle cannot discover growth by reading at the previous EOF. There is no cross-file snapshot or mmap guarantee.

For isolated tests, build the lab image below. Run `bash lab/s3.sh directory` for the [directory checks](docs/m3.zh-CN.md) or `bash lab/s3.sh read` for [read, replacement and write protection checks](docs/m4.zh-CN.md). These scripts create disposable buckets and require a local Docker engine with FUSE access.

## Troubleshooting

- If mounting fails, check `test -c /dev/fuse`, `fusermount3 -V`, device permissions and that the mountpoint is empty. Run as the mount owner.
- For access denied, verify the selected profile, signing region (default `us-east-1`), clock, bucket policy and endpoint. Use `--check-s3` below. A successful listing alone does not prove object access.
- For missing paths check case, key spelling and same-name prefixes. For ESTALE close and reopen. For timeouts or EIO check connectivity and server logs before retrying and verify copied bytes.
- For a busy mount close files and leave the directory in every shell before retrying `fusermount3 -u`. For a disconnected mount unmount before restarting.
- Listing buffers a snapshot before returning the first entry. Large directories and repeated stat calls can be expensive. See the [measured costs](docs/t20/README.md).

## Local configuration check

With Rust 1.98.1, use an empty directory to check the CLI locally. The command does not load credentials, contact S3 or mount a filesystem. Omit credentials from the endpoint. Plain HTTP requires a loopback host and explicit opt-in.

```sh
mountpoint=$(mktemp -d)
"$HOME/.local/bin/rustfs-fuse" mount example-bucket "$mountpoint" --endpoint http://127.0.0.1:9000 --allow-http --check-config
rmdir "$mountpoint"
cargo test --locked --all-targets
```

## S3 preflight

With an existing AWS SDK credential profile or environment credentials for a **trusted** endpoint, use the following command to test bucket listing. Replace the example origin, region and bucket with your own. Never pass secrets in URLs or CLI arguments.

```sh
mountpoint=$(mktemp -d)
"$HOME/.local/bin/rustfs-fuse" mount example-bucket "$mountpoint" --endpoint https://storage.example.org --region us-east-1 --check-s3
rmdir "$mountpoint"
```

This invokes path-style ListObjectsV2 with a one-key limit. Success checks ListBucket permission only. For a disposable local test of GetObject, conditional ranges and credential rejection, build the lab image below and run `bash lab/s3.sh sdk`. The SDK lab uses a temporary bucket and separates the writer from the reader. See [M2 validation](docs/m2.zh-CN.md).

## Development checks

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

## Integration and release checks

After building the lab image above, run `bash lab/verify.sh "/tmp/rff-check-$(date +%s)"`
on a trusted isolated host. Exit 77 means FUSE prerequisites were unverified.
For the isolated metadata and permissions regression alone, run
`bash lab/s3.sh metadata`. It uses a temporary reader policy, an independent
writer and a counting proxy. See [request attribution and regression
results](docs/p01-p02/README.md). The full suite includes this stage and the
[experimental metadata coalescing comparison](docs/p03/README.md). Run
`bash lab/s3.sh coalesce` for the comparison alone. Coalescing is disabled
by default and does not change the mount TTL.

Ordinary CI does not request device access. See the [acceptance report and
packaging instructions](docs/m5.zh-CN.md) and [T20 comparison](docs/t20/README.md).

Run `bash lab/s3.sh reuse` on the same isolated host to reproduce the
[LIST attribute experiment](docs/p04/README.md). The experiment is off by
default. The verified path retains live permission checks and does not reduce
the number of requests for a single-reader stat.

## Community / 参与贡献

[Report a bug, suggest an improvement or ask a question](https://github.com/dalexhu/rustfs-fuse/issues/new/choose)
· [Contributing / 贡献指南](CONTRIBUTING.md)
· [Private security reports / 私密漏洞报告](SECURITY.md)

## License

Apache-2.0. See [LICENSE](LICENSE) and [CHANGELOG](CHANGELOG.md).
Binary bundles include a third-party inventory and dependency notices.
