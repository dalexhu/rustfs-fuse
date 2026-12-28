# W15 · alpha.2 写放大基准

[English](README.md) · [规划](../v0.2.0-alpha.3.zh-CN.md) · [分组测量](summary.md) · [逐样本压缩数据](raw.jsonl.gz)

2026-12-28 UTC，[原生测试](https://github.com/dalexhu/rustfs-fuse/actions/runs/52397948701)使用已发布的 [alpha.2 包](../v0.2.0-alpha.2-release.zh-CN.md)和 RustFS 1.1.0。12 组作业首次运行均通过，每组连续两轮。三条路由各覆盖 37 个操作与大小组合，共 6,660 个正式样本及 666 个预热样本。7,326 次独立逐字节比对全部通过，24 个隔离环境均确认清理。代理每轮均有四个后端成功处理 PUT。

## 流量花在哪里

已有 64 MiB 对象在 N1、D1 固定 A 和 D1 代理上的计数如下，三条路由一致。请求数不含独立验证，零字节 PUT 仍算一次请求。

| 操作 | 下载 D | 上传 U | S3 请求数 |
| --- | ---: | ---: | ---: |
| 读写打开，不修改，执行 fsync | 64 MiB | 0 | 66 |
| 截断为零 | 64 MiB | 0 | 70 |
| 截断后写 4 KiB | 64 MiB | 4 KiB | 70 |
| 截断后完整覆盖 | 64 MiB | 64 MiB | 70 |
| 改写一个字节，执行一次或两次 fsync | 64 MiB | 64 MiB | 70 |

建议优先实施 W16。截断打开仍下载旧内容，覆盖写入 4 KiB 时的正文传输量是应用写入量的 16,385 倍。若能跳过首次下载，每次符合条件的保存可减少 64 MiB。W17 则针对单字节改写依旧整对象上传的问题。单独再执行一次 fsync 没有产生额外 PUT。4 KiB 文件使用 Vim 备份保存时下载 16 KiB、上传 8 KiB，使用 sed 替换时下载和上传各 8 KiB。两种编辑器保存都应与单次原地 pwrite 分开评估。

改写 64 MiB 对象中一个字节时，从打开到关闭的两轮中位耗时分别为 N1 1,012.06 / 1,012.41 ms，固定 A 1,359.43 / 1,329.62 ms，代理 1,361.51 / 1,361.99 ms。各路由使用独立虚拟机，这些基线不适合直接给路由排名。

## 计量边界

- 每条路由和操作组组合独占一台托管 Linux x86_64 虚拟机，连续运行两轮。每轮新建桶和 RustFS 1.1.0 环境。N1 为单节点，固定 A 和代理为 D1 单机四进程、16 个 tmpfs 盘组成一个纠删码集合。代理必须有至少两个后端成功处理 PUT。D2 待分配专用主机。作业间硬件可能不同，耗时仅在同一作业内比较。
- 每次使用新键、非 root 用户和新挂载。读写工作区在挂载时加载命名空间，因此旧对象在挂载前准备，初始内容为字母 a，末尾换行。计时从打开到关闭，关闭后通过独立 S3 路径逐字节核对，再卸载和清理。准备、挂载、独立读回和清理不计入操作耗时。D1 从 B 准备数据，从 C 验证。
- 计数代理仅观察挂载客户端。D 为 206 返回的对象正文，U 为 PUT 的 Content-Length，alpha.2 的服务端复制量 C 为零，L 为传给 pwrite 的字节数。仅当 L 已知且为正数才给出 U/L 和 (D+U)/L。HTTP 包含协议开销，请求按状态、方法和键角色分类。该写路径禁用 SDK 和代理自动重试。异常状态、内容不匹配、记录损坏或缺失清理均使测试失败。编辑器临时路径预期出现的 HEAD 未命中保留计数。
- Vim 和 sed 统计含启动在内的子进程总耗时，不从结果长度推算应用写入字节或各系统调用耗时。Vim 使用 backupcopy=no、writebackup、fsync，禁用交换文件。两种编辑器均把 4 KiB 文本首字母 a 改成 b。原文件和最终文件共用目标键，因此合并统计该键，备份和临时键单列。
- 其他操作覆盖 4 KiB、1 MiB 和 64 MiB。单字节位置从 42 开始，每次加 7919 并按文件长度取模。4 KiB 块写按同一序列调整至块不越界。分散写在四个四分区各写一个字节。跨界写在 64 MiB 文件中跨越 8 MiB 边界。重复同步在同一描述符写一个字节后连续 fsync 两次。empty、short、rewrite 分别在 O_TRUNC 后写入零字节、4 KiB 或完整新内容。create 写满新对象。shrink 缩短一半。append 在末尾写一个字节，grow 扩展 4 KiB，二者排除已达上限的 64 MiB。noop 以读写模式打开，不改动内容，执行 fsync 后关闭。
- 每格预热 3 次、正式 30 次。报告中位数、各阶段与逐样本总耗时的最近秩 p95、每 2 ms 采样的暂存分配峰值、进程 VmHWM 最大值。短时峰值可能漏采。节点计数按轮保存前后快照，依次为接收、发送、cgroup 块读取和写入字节。不可用的块计数记为 null。包含逐样本准备及独立验证流量。共享网络命名空间、环回与 tmpfs 均会影响结果，不能据此推导物理磁盘写放大。
- 此处为 alpha.2 对照。W16、W17 仍须在同机同输入下交替测试对照与候选包。服务端复制实验须增加复制范围计量及对应的请求序列校验。当前校验器专门检查 alpha.2 行为。

## 复现

使用 Python 3.11 及以上版本离线核对压缩记录。
```bash
set -euo pipefail
python3 -B lab/w15_test.py
python3 -B lab/summarize_w15.py docs/w15/raw.jsonl.gz \
  --run 52397948701 --commit 8a6c0d6a202cf0f06023f79e67c24c850066d8ea | diff - docs/w15/summary.md
```

单组冒烟测试需要 [W07 环境](../w07/README.zh-CN.md)、Python 3.11 及以上版本、gh、Docker、mc、jq 和支持 FUSE 及 amd64 的 Linux Docker 服务。先确认 Docker 上下文指向隔离环境，使用空的 dist/packages 和新的输出目录。冒烟测试仅覆盖一组，每格一次，不能计入原生验收。
```bash
set -euo pipefail
mkdir -p dist/packages
for tag in v0.1.0 v0.2.0-alpha.2; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
docker build --platform linux/amd64 -t local/rff-w89:dev - <lab/Dockerfile.validation
bash lab/w15.sh N1 random smoke
```

完整测试将 TEST_REF 设为包含 W15 工作流和脚本的 GitHub 分支或标签。原始日志请私下保存，校验后的压缩包保留逐样本指标和匿名运行编号。本轮由托管工作流运行负载，下载后在本地执行汇总校验。后续工作流增加了相同的自动校验步骤。
```bash
set -euo pipefail
gh workflow run native.yml --ref "$TEST_REF" -f suite=w15
# RUN_ID = ID of the new manual run
gh run watch "$RUN_ID" --exit-status
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w15.XXXXXXXX")
gh run download "$RUN_ID" --pattern 'N1-*' --pattern 'A-*' --pattern 'proxy-*' -D "$work/raw"
sha=$(gh run view "$RUN_ID" --json headSha --jq .headSha)
python3 -B lab/summarize_w15.py "$work/raw" --run "$RUN_ID" --commit "$sha" \
  --pack "$work/raw.jsonl.gz" >"$work/summary.md"
```
