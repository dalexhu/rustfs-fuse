# W10 · 写入恢复与单字节改写

[English](README.md) · [验证计划](../v0.2.0-alpha.2.zh-CN.md) · [W09](../w09/README.zh-CN.md)

2026-12-28（UTC），使用已发布的 [alpha.1 Linux x86_64 包](../v0.2.0-alpha.1-release.zh-CN.md)和 RustFS 1.1.0。客户端二进制保持原样。本轮增加故障测试和性能测量。两项原生作业各自使用一次性 GitHub 托管虚拟机，以下性能数据均来自同一台虚拟机。

## 修改一个字节的成本

[原生作业](https://github.com/dalexhu/rustfs-fuse/actions/runs/52391494166) · [汇总](bench.md) · [逐次测量](bench.jsonl) · [环境](bench.txt)

改写 64 MiB 对象中的一个字节，需要下载和上传各 64 MiB。从文件打开到 fsync 返回，单机中位耗时 769 毫秒，固定转发至 A 为 1,223 毫秒，代理轮转为 1,226 毫秒。先逐样本合计打开、改写和同步时间，再取中位数，不含关闭和独立校验。九组的本地写入中位耗时都低于 1 毫秒，主要成本在获取和提交完整对象。这些数据不足以认定两条集群路径之间存在明显性能差距。

| 对象 | N1 同步 p95 | D1 固定 A | D1 代理 |
| --- | ---: | ---: | ---: |
| 4 KiB | 10.05 ms | 41.78 ms | 47.66 ms |
| 1 MiB | 19.15 ms | 56.14 ms | 47.77 ms |
| 64 MiB | 421.92 ms | 509.05 ms | 483.52 ms |

每组预热 3 次、正式测量 30 次。297 次字节比对均通过，失败样本 0，正式样本 270。[汇总脚本](../../lab/summarize_w10.py)给出中位数、最近秩 p95、暂存空间采样峰值和进程 RSS 高水位最大值。请求数和 HTTP 字节由面向客户端的计数代理统计，不计独立读回和集群内部流量。D1 由四个进程和 16 个 tmpfs 盘组成一个纠删码集合，标准校验分片数为 4。N1 使用单机存储。结果仅代表测试环境。

## 故障与恢复

[原生作业](https://github.com/dalexhu/rustfs-fuse/actions/runs/52392057551) · [汇总](faults.md) · [逐次记录](faults.jsonl) · [环境和触发记录](faults.txt)

重启测试使用四个进程，每节点保留一个 Docker 卷，形成一个纠删码集合，标准校验分片数为 2。挂载前先在相同布局的独立集群运行 W08 的 360 场竞争。测试通过运行标签、数据卷和容器 ID 核对节点，仅停止本轮创建的 C、D 节点，随后启动原容器。测试结束清理临时卷。

- **响应丢失。** 转发 PUT 前断连、收到服务端成功响应后丢弃回复，应用都收到错误。只有后者实际写入。两种情况下都能离线导出草稿，在线核对可区分原始内容和已匹配的草稿。不能仅凭 fsync 失败断定远端未写入。
- **本地故障。** 填满 2 MiB tmpfs 触发 ENOSPC，撤销写权限触发 EACCES，均未发布部分编辑。确认 fsync 成功后强制结束挂载进程，重挂仍可读到新内容。
- **替换。** 目标提交后，在清理源之前终止客户端或从外部更新源。目标仍可读取，原始源或外部新版保留，导出记录保留 cleanup 状态。
- **节点离线。** 通过 D 暂存后，停止 D 或同时停止 C 和 D。测试代理将同一环回入口切换到 A，先发独立 S3 PUT 再执行 fsync。三节点在线时两次写入均成功。两节点在线时独立 PUT 返回 503，fsync 失败。重入后原始内容保留，草稿可导出。切换由实验代理控制，客户端仍只使用一个入口。

原生环境 27 次故障注入全部通过。三次重启单节点后，四个入口全部读回预期内容最长用时 0.783 秒。重启两个节点后最长用时 6.903 秒。两节点离线的三轮独立 PUT 均返回 ServiceUnavailable。

九类故障各重复三轮。PUT 计数只覆盖挂载代理，独立探测和预置对象另计。21 个保留待处理记录的场景中，离线和在线导出字节一致，恢复期间零变更请求。每次重入都重新检查此前的故障键。节点故障从发出启动请求计时，First 是首次读到正确内容的时间，可能来自仍在线的节点。All 是首轮四个入口均读回正确内容的时间，验收上限 300 秒。其余行表示会话结束后执行读回的时间。读回一致无法证明物理分片已修复或整台主机故障后仍然持久。独立多机 D2 和生产环境持久性均未验证。

### 保存失败后的处理

停止编辑并保留暂存目录。挂载进程退出后，按[恢复步骤](../w04/README.md)先离线导出到新目录，再换一个导出目录，对原始 endpoint 和桶执行只读核对。比较草稿和远端摘要。如果不同，先保留两份，人工确认后再恢复到新键。内容相同也无法证明是哪一次请求写入的。

## 复跑

准备满足 [W06](../w06/README.zh-CN.md) 和 [W07](../w07/README.zh-CN.md) 条件的隔离 x86_64 Docker 主机。非 root 用户挂载需要测试容器使用 /dev/fuse、SYS_ADMIN 及容器级 AppArmor 例外。仅使用脚本创建的实验资源。故障作业会停止自己的节点、修改自己的临时账号权限。在含有 W10 的受信版本上，可在手动工作流 Native validation 中选择 baseline、bench 或 faults。也可从干净检出和空的 dist/packages 目录执行以下命令。

```bash
set -euo pipefail
docker build --platform linux/amd64 -t local/rff-w89:dev - < lab/Dockerfile.validation
for tag in v0.2.0-alpha.1 v0.1.0; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
bash lab/w10.sh bench
bash lab/w10.sh faults
```

每次执行将记录保存在独立的 dist/w10.* 目录中。失败时退出码非零。以下命令可以离线复核记录。

```bash
set -euo pipefail
python3 lab/summarize_w10.py docs/w10/bench.jsonl | diff - docs/w10/bench.md
python3 lab/check_w10_faults.py docs/w10/faults.jsonl | diff - docs/w10/faults.md
```

[本地 W04 回归](w04.txt) · [本地 W09 回归](w09.txt) · [本地故障记录](local.txt)。本地使用 ARM64 上的模拟 amd64 用户空间。W04 使用启动脚本临时副本选择 amd64 测试镜像和下载的程序。本地耗时未混入原生结果。
