# W17 · 原地改写的条件分块复制实验

[English](README.md) · [规划](../v0.2.0-alpha.3.zh-CN.md) · [FUSE 基准](../w15/README.zh-CN.md) · [S3 条件写](../w08/README.zh-CN.md) · [FUSE 实验](client.zh-CN.md) · [智能提交](smart.zh-CN.md) · [合并复制范围](compact.zh-CN.md) · [批次检查点](wave.zh-CN.md) · [首次编辑日志](dsync.zh-CN.md) · [多轮稳定性](stability.zh-CN.md) · [完整编辑周期](cycle.zh-CN.md) · [合并读取与残留清理](bulk.zh-CN.md) · [ARM64 · 直连提交与网络成本](arm.zh-CN.md)

本实验检查 RustFS 1.1.0 能否通过七个条件范围复制和一个上传分块重建同一键，并拒绝过期源和覆盖新版本的提交。验证范围限于隔离的 S3 操作，Rust 客户端恢复、FUSE 保存耗时、物理磁盘成本和跨主机安全性均须单独验证。

## 决策

**分块路径应限于实验环境。D1 的复制 p95 在两轮中分别上升 32.27% 和 30.44%，均超过 10% 门槛。** 2026-12-28 UTC，[原生两轮验证](https://github.com/dalexhu/rustfs-fuse/actions/runs/52400664124)在同一台托管 Linux x86_64 虚拟机完成。四个新建环境中，56 次竞争均返回一个 HTTP 200 和一个 412。56 个故障用例均保留预期远端内容和草稿。240 个正式样本与 24 个预热样本通过逐字节校验。每轮退出时均无遗留未完成上传。

| 轮次 | 布局 | 整对象 PUT p95 ms | 分块复制 p95 ms | 变化 |
| ---: | --- | ---: | ---: | ---: |
| 1 | N1 | 538.89 | 432.69 | -19.71% |
| 1 | D1 | 768.92 | 1017.03 | +32.27% |
| 2 | N1 | 542.41 | 438.54 | -19.15% |
| 2 | D1 | 720.25 | 939.47 | +30.44% |

[第一轮](native-1.md) · [数据](native-1.jsonl) · [第二轮](native-2.md) · [数据](native-2.jsonl) · [环境](host.txt)

[本机演练](local.md)及[数据](local.jsonl)来自 ARM64 上的 amd64 模拟用户空间，与其他负载并行运行。本机 D1 的复制 p95 上升了 13.90%，不计入上表原生结果。[首次托管运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52400457127)因工作容器无权读取宿主私有目录，在探针启动前结束。修复后的启动脚本仅挂载可读的公开辅助脚本子目录。

## 验证内容

- [启动脚本](../../lab/w17.sh)仅调整 [cluster.sh](../../lab/cluster.sh) 的临时副本。每次新建隔离桶、测试用户和网络。非 root 工作容器只读挂载辅助源码。权限在 W08 基础上增加 ListBucketMultipartUploads，便于独立检查清理结果。中止未完成上传还需要 AbortMultipartUpload。脚本不接收现有 S3 地址或桶。
- [探针](../../lab/w17.py)只使用未启用版本控制的临时桶和普通对象。N1 为单节点，D1 在同一主机上运行 A–D，16 个 tmpfs 盘组成一个纠删码集合，标准校验分片数为 4。D1 每个客户端通过环回网关固定访问一个后端，网关不重试。没有使用 D2 跨主机资源。
- 过期源用例在启动上传后替换首字节，要求范围复制返回 412。过期目标用例在复制与分块上传完毕、提交之前替换对象，要求条件完成返回 412。错误分块 ETag 须得到 400 InvalidPart。合法三分块上传改写中间 8 MiB，复制末尾 4 个字节。检查各节点首次 HEAD 和 GET，逐字节比对后仅以已验证的 ETag 条件删除。
- 竞争者 M 先从同一键复制 8 MiB，再上传 4 字节的修改。P 为直接条件 PUT。两者使用相同基准 ETag，在完成上传或 PUT 前同步起跑。N1 上 MP 和 MM 各两次，D1 上全部六个节点对分别按两个方向运行 MP 和 MM。每次必须有一个 200 和一个 412 或 409，各节点首次 HEAD 和 GET 均须与胜者一致。ETag 仅用于条件检查，[W08](../w08/README.zh-CN.md) 表明仅凭 ETag 相同无法确认元数据未变。
- [故障代理](../../lab/w17_faults.py)在私有目录保存完整草稿和测试专用意图，包含上传 ID 和分块标签。对复制、上传、完成和中止分别注入外部替换、转发后丢失响应、收到后端响应后仅终止本次 SDK 子进程三种情况。另在复制及完成时各合成一条 HTTP 200 XML Error 响应，不转发请求，要求 SDK 识别错误。这两条合成响应不代表在 RustFS 上观察到了异常响应。
- 每种布局 14 项故障均要求只发一次、草稿及意图不变，并核对远端结果。外部替换后仍可暂存脏分块或中止上传，这两种操作均须保留外部写入的内容。完成阶段丢失响应或进程退出时，新版本可能已提交。通过独立读取核对，不重放，也不回退为整对象 PUT。仅中止仍在清单中且属于本次操作的上传 ID。遇到截断的清单拒绝继续，核查无剩余上传并确认带标签的资源已经清理。此处逐条测试 SDK 请求，未模拟整机掉电，也未执行正式客户端恢复日志。

## 基准边界

两种方法均用一次条件 GET 将 64 MiB 读入内存，翻转一个字节并条件提交。修改位置在八个 8 MiB 分块间轮换。每对连续修改同一位置两次以恢复原始内容，交替执行顺序。第二次修改使用前次提交返回的 ETag。每次保存后通过单独 GET 逐字节核对，D1 从节点 D 读回。最后一对完成后再核对所有节点。成功的复制路径须上传一个脏分块并复制七个源范围。请求次数、PUT 长度和复制区间来自 SDK 发送前事件，下载字节由 GET 实际响应内容计量。不计报头、XML 和独立验证。

| 方法 | 下载 | 上传 | 复制范围 | 客户端对象正文 | 请求数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 整对象条件 PUT | 64 MiB | 64 MiB | 0 | 128 MiB | 2 |
| 条件分块复制 | 64 MiB | 8 MiB | 56 MiB | 72 MiB | 11 |

上传正文减少 87.5%，客户端对象正文总量减少 43.75%，代价是额外九个请求。复制范围只反映逻辑字节，不能推断磁盘写入或纠删码成本。计时从首次 GET 到 PUT 或完成上传返回，不计准备、校验和清理。每种布局的每种方法预热 3 次、正式测量 30 次。p50 为中位数，p95 为排序后第 29 个观测值。只在同一轮内比较配对方法。[W15](../w15/README.zh-CN.md) 的 FUSE 路径使用更小的范围读取并包含本地暂存。

## 复现

请先确认 Docker 上下文指向隔离的本机实验环境，准备好 [W07 依赖](../w07/README.zh-CN.md)、Python 3.11 及以上版本和 amd64 容器支持。原始日志保留在私有目录。本实验不需要 FUSE 设备。

```bash
set -euo pipefail
umask 077
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w17-run.XXXXXXXX")
docker build --platform linux/amd64 -t local/rff-w89:dev - <lab/Dockerfile.validation
for route in N1 D1; do
  bash lab/w17.sh "$route" >"$work/$route.log"
done
python3 -B lab/w17_check.py "$work" --pack "$work/evidence.jsonl"
python3 -B lab/w17_check.py "$work/evidence.jsonl" --require-budget
```

最后一条命令还会在任一布局复制路径 p95 比整对象 PUT 回退超过 10% 时返回非零。即使通过这一 S3 筛查，也不能直接启用客户端路径。以下离线命令复算汇总并执行负例检查。

```bash
set -euo pipefail
for stem in local native-1 native-2; do
  python3 -B lab/w17_check.py "docs/w17/$stem.jsonl" | diff - "docs/w17/$stem.md"
done
python3 -B lab/w17_test.py -v
```

[本地 PUT 与重复编辑实验](../arm-transfer/README.zh-CN.md)

[本地同步与存储延迟实验](../arm-lean/README.zh-CN.md)

[三轮稳定性验证](../arm-stability/README.zh-CN.md) · [发布评估](../arm-stability/release.zh-CN.md)
