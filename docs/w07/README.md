# W07 · Isolated D1 cluster

[简体中文](README.zh-CN.md) · [Plan](../v0.2.0-alpha.2.en.md) · [Native run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52387473803) · [Linux CI](https://github.com/dalexhu/rustfs-fuse/actions/runs/52387471605)

On 2026-12-28, a hosted x86_64 Linux runner created and removed three clusters on a single host. All four RustFS processes reported online in one erasure set. Each cycle used a new Docker network, credentials, bucket and isolated storage. The job repeated the [standalone baseline](../w06/README.md) before testing D1.

| Mode | Storage per node | Observed layout | Cycles |
| --- | --- | --- | --- |
| memory | Four independent tmpfs mounts, 512 MiB limit each | 16 online, standard parity 4 | 2 consecutive |
| volumes | One Docker volume | 4 online, standard parity 2 | 1 |

RustFS 1.1.0 rejected four local Docker volumes backed by a single device per node. We left this check enabled. The 16-drive layout uses volatile filesystems and loses data when the containers stop. Only the volume layout is a candidate for restart testing within a run. The script removes all test volumes on exit. Neither layout supplies independent physical failure domains. The management response exposed parity and set size. Actual read and write quorum thresholds remain unmeasured pending W10.

Each cycle rotated a random marker write across four fixed routes and the proxy. All five routes returned the expected marker after each write, giving 25 comparisons per cycle and 75 on the hosted runner. A separate SDK check wrote through B, read through C and checked the proxy. The route log showed four distinct backends and all four served the proxy. Cleanup checks found no labeled containers, volumes or networks. D1 here used the S3 API only. W08 will test competing conditional requests before W09 exercises distributed FUSE writes. D2 remains untested.

[Hosted topology and routes](cluster.txt) · [Local cycles](local.txt) · [Standalone regression](standalone.txt)

Local ARM64 Docker repeated one volume cycle and two consecutive memory cycles with an emulated amd64 Debian probe. The modified harness also passed the original 15 standalone package checks. The hosted run is the native evidence.

## Repeat

Use a disposable Docker host with Bash, curl, OpenSSL, jq, MinIO mc and outbound access for images and Debian packages. Ensure sufficient memory for four RustFS processes. Run from the repository root.

```bash
set -eu
bash lab/cluster.sh memory
bash lab/cluster.sh memory
bash lab/cluster.sh volumes
```

[cluster.sh](../../lab/cluster.sh) pins nginx and reads the RustFS digest from [s3.sh](../../lab/s3.sh). Ports published on the host use random loopback bindings. Inside the gateway network namespace, `RFF_LAYOUT=D1` permits A–D on 9101–9104 and proxy on 9105. The four direct routes each forward to one fixed node. The proxy rotates nodes. nginx preserves Host, disables caching and disables automatic upstream retries. The lab uses a bucket-scoped account for marker checks.

[Route selection](../../lab/lab_routes.py) defaults to `RFF_MOUNT=proxy`, `RFF_WRITER=B` and `RFF_READ=C` on D1. The fault proxy forwards to the mount route. The read-only shell check uses the same mount mapping. Without a layout override the standalone endpoint remains 127.0.0.1:9000. Unknown routes fail closed.
