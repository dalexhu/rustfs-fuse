# W16 · Linux FUSE 截断覆盖保存

[English](README.md) · [Alpha.3 规划](../v0.2.0-alpha.3.zh-CN.md) · [W15 基线](../w15/README.zh-CN.md) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52400388265) · [并发检查复验](guards.zh-CN.md) · [本地日志](journal.zh-CN.md) · [预写意图与并发读取](pipeline.zh-CN.md) · [确认后清理](retire.zh-CN.md) · [草稿同步](data.zh-CN.md) · [并行同步](paired.zh-CN.md) · [打开尾延迟](direct.zh-CN.md) · [首次写入、目录同步与 PUT](barrier.zh-CN.md) · [ARM64 · 首次写日志与目录同步](arm.zh-CN.md)

**2026-12-28 UTC 性能门槛未通过。** 15 个原生作业均执行完成，30 个环境均确认清理。正确性和流量检查通过。下载后独立核对发现，按路由、操作、大小、轮次划分的 72 个单元格中 **7 个**超出 10% 延迟预算。本轮工作流只运行测试负载，作业成功不能作为发布放行依据。

首次运行使用测试提交 `f59c331fabfd5e47f5dfe05db8e4aa90627b1e2f`，x86_64 可执行文件 SHA-256 为 `bad09c512aee67bff868b0159b4fb7578266890aff94ef6a446107282af7f443`，对照为[已发布 alpha.2 包](../v0.2.0-alpha.2-release.zh-CN.md)。2,376 对记录共完成 4,752 次完整内容核对，包含 432 个预热样本和 4,320 个正式样本。安全行为测试六轮全部通过，代理作业观察到 2 至 4 个后端成功处理 PUT。

所有符合条件的截断保存均未下载旧对象正文，上传量等于新文件长度。将 64 MiB 对象替换为 4 KiB 时，请求数从 70 降至 7，客户端正文传输倍数由 16,385 降至 1。该场景在各路由两轮的 p95 降幅为 90.46% 至 96.20%。单字节改写对照的请求数及整对象流量保持不变。

## 超限项

| 路由 | 操作 | 轮次 | 字节 | 对照 p95 毫秒 | W16 p95 毫秒 | 变化 % | ≤ 10% |
|---|---|---|---|---|---|---|---|
| A | byte | 1 | 4096 | 35.621293 | 40.099247 | +12.57 | FAIL |
| A | byte | 2 | 4096 | 33.589113 | 38.084136 | +13.38 | FAIL |
| N1 | rewrite | 2 | 1048576 | 28.425784 | 41.703505 | +46.71 | FAIL |
| proxy | byte | 2 | 1048576 | 55.139208 | 69.712470 | +26.43 | FAIL |
| proxy | rewrite | 1 | 4096 | 221.239272 | 252.989098 | +14.35 | FAIL |
| proxy | rewrite | 1 | 1048576 | 178.079675 | 220.066380 | +23.58 | FAIL |
| proxy | rewrite | 2 | 4096 | 108.366981 | 139.761386 | +28.97 | FAIL |

四项为完整覆盖，三项为不走快路径的原地改写对照。固定 A 的 4 KiB 单字节改写和代理的 4 KiB 完整覆盖均连续两轮超限。原因尚未查明。例如 N1 第二轮 1 MiB 完整覆盖的中位数从 26.08 降至 21.23 毫秒，但 fsync p95 从 17.64 升至 31.33 毫秒。发布前应在受控主机排查打开与 fsync 的长尾，再复跑完整配对检查。

## 行为变化

首次以可写 O_TRUNC 打开已有的非空普通对象时，客户端可直接创建空的私有暂存文件。[工作区](../../src/writeback/mod.rs)保留初始 ETag、原始长度和配额检查。若有其他打开的描述符、已有暂存、失败、脏数据或已解除链接的对象，则不走快路径。编辑意图写入失败时不会安装空暂存文件。打开文件本身不会覆盖远端内容。

[S3 客户端](../../src/s3.rs)继续检查 HEAD 和标签，还会以原始 ETag 为 If-None-Match 条件请求第一个字节。只有 HTTP 304 允许跳过旧正文暂存。成功返回正文时回退到原有条件读取路径，权限错误则拒绝打开。最终保存仍要复核元数据并通过条件 PUT 上传整个新对象。随机改写、跨键重命名语义、单写者和 64 MiB 限制保持不变。

## 测试范围

[配对测试程序](../../lab/w16.py)覆盖四种操作。empty、short 和 rewrite 以 O_TRUNC 打开后分别写入零字节、4 KiB 或与原文件等长的新内容。byte 在原文件内改写一个字节，偏移为 (42 + 7919 × 重复序号) 对文件长度取模。每次挂载前准备旧对象，从打开计时到关闭，关闭后独立逐字节核对完整内容，再删除临时对象。验证、挂载、卸载和清理均在计时范围以外。

N1 为单节点 RustFS 1.1.0。固定 A 和代理均为 D1，同一虚拟机四进程，16 块 tmpfs 盘组成一个纠删码集合。固定路径经 A，代理轮转转发。D1 通过 B 准备数据，从 C 独立验证。跨物理主机 D2 尚未测试。

每种路由和操作组合各自使用一个 GitHub 托管 Linux x86_64 作业，每个作业连续建立两轮新环境。每个大小、每轮的已发布 alpha.2 包和 W16 优化构建在同一虚拟机上配对执行。每次重复交换先后顺序，第二轮反转起始顺序。W16 测试程序的版本号仍为 alpha.2，使用可执行文件摘要和测试提交区分。本次未发布新版本。

独立的安全行为测试包括代理允许 HEAD 但拒绝范围 GET、旧描述符可见性、空文件提交、并发删除和替换、配额耗尽、元数据变化，以及同步前强制终止挂载进程。后者验证原内容仍在且草稿可离线导出。强制终止进程无法模拟主机或存储掉电。代理拒绝测试覆盖客户端错误处理，不能证明所有 S3 实现上的权限策略等价。

## 数据口径

[配对结果](summary.md) · [脱敏逐样本记录](raw.jsonl.gz) · [校验器](../../lab/summarize_w16.py)

- 每个大小、每轮各预热 3 对，正式测试 30 对。最近秩 p95 取打开至关闭总耗时从小到大排列的第 29 项。按同一单元格两个版本未舍入的纳秒值比较 p95，分别报告所有增幅超过 10% 的单元格。不合并路由、轮次或大小来抵消超限。
- L 为应用写入字节数，D 和 U 分别为挂载客户端下载、上传的对象正文字节。原地修改对照 byte 的 L=1。L=0 时不计算倍数。两版均未进行服务端复制。请求数包括 HEAD、标签、LIST 和条件 GET，HTTP 字节数包含协议开销。独立验证绕过计数代理。
- 各阶段耗时列给出中位数和 p95，单位为毫秒。HTTP 字节为中位数。每 2 ms 采集一次暂存分配量，可能漏掉短时峰值。RSS 为进程内存高水位最大值。不同作业的硬件可能不同，仅比较同一作业内的两个版本。

## 复现

在仓库根目录使用 Python 3.11 及以上版本核对所有记录并重新生成历史报告。报告模式在表中保留 p95 超限项，仍会拒绝不完整或格式错误的记录。

```bash
set -euo pipefail
python3 -B lab/w16_test.py
python3 -B lab/summarize_w16.py docs/w16/raw.jsonl.gz --report-only \
  --run 52400388265 --commit f59c331fabfd5e47f5dfe05db8e4aa90627b1e2f | diff - docs/w16/summary.md
```

完整原生测试需将 TEST_REF 设置为含 W16 工作流的分支或标签，RUN_ID 设置为新作业返回的运行编号。检查性能门槛时省略 --report-only。退出码 2 表示数据验证后发现 p95 超限。原始目录须包含 15 个作业产物及 w16-binary。原始日志请私下保留。

```bash
set -euo pipefail
gh workflow run native.yml --ref "$TEST_REF" -f suite=w16
gh run watch "$RUN_ID"
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w16.XXXXXXXX")
gh run download "$RUN_ID" -D "$work/raw" \
  --pattern 'N1-*' --pattern 'A-*' --pattern 'proxy-*' --pattern 'w16-binary'
sha=$(gh run view "$RUN_ID" --json headSha --jq .headSha)
python3 -B lab/summarize_w16.py "$work/raw" --pipeline --run "$RUN_ID" --commit "$sha" \
  --pack "$work/raw.jsonl.gz" >"$work/summary.md"
```

[本地 PUT 与重复编辑实验](../arm-transfer/README.zh-CN.md)

[本地同步与存储延迟实验](../arm-lean/README.zh-CN.md)

[三轮稳定性验证](../arm-stability/README.zh-CN.md) · [发布评估](../arm-stability/release.zh-CN.md)
