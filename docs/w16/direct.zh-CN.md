# W16 · 截断打开和草稿同步的尾延迟

[English](direct.en.md) · [上次实验](paired.zh-CN.md) · [分阶段对照](open-tail.md) · [完整矩阵](direct.md) · [样本](direct.jsonl.gz) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52437029727) · [首次写入、目录同步与 PUT](barrier.zh-CN.md)

**45/48 组达标，暂不启用。** A 的 1 MiB 清空第二轮从 +22.17% 回到 +1.69%，4 KiB 重写第一轮从 +35.72% 回到 −16.76%。同机 paired 在这两组也达标，不能认定修复。对比同机 paired，48 组 p95 变化的中位数为总耗时 −0.36%、打开 +1.14%、草稿同步 +4.63%。

新增三组超限均为 4 KiB。以下按总耗时第 29 位回看同一次保存，各阶段分位数不能相加。

- A 短写第二轮 +12.34%。总计 60.79 ms，PUT 26.19 ms，打开时远端检查 14.79 ms。
- 代理单字节第一轮 +28.93%。总计 101.20 ms，写入占 74.69 ms。此处没有单独计时首次写日志，无法分离日志与其他写入开销。
- 代理短写第二轮 +17.38%。总计 295.41 ms，打开 175.46 ms，临时日志 174.02 ms 与远端检查 7.09 ms 重叠，提交意图安装及清理又各用 43.02、54.57 ms。

36 组截断操作各取最慢两次，最大观测区间有 53/72 次是 PUT，4 次为打开临时日志，3 次为草稿同步。仅优化草稿无法覆盖主要长尾。

### [暂存介质对照](storage.md) · [原始数据](storage.jsonl.gz)

另在 Linux ARM64 上并行运行 A 和代理两个隔离集群，每组交替使用 Docker 可写层与 tmpfs，二者使用同一 direct 二进制。每种介质先预热 3 次，再测 30 次，轮号仅标记对应的历史组。代理短写的打开 p95 从 43.97 降至 4.71 ms，草稿同步从 39.29 降至 0.0017 ms，PUT 仍约 8 ms。代理单字节写入 p95 从 40.34 降至 0.0723 ms。五组总 p95 均下降，支持本地存储路径影响尾延迟的判断。该对照改变了文件系统和持久性，无法定位物理设备，不能替代原生门禁。保留持久化屏障，下一步在持久卷分离首次写日志和目录同步耗时。

## 实现

direct 实验用 O_DSYNC 写入私有 Editing 和 Sending 日志。先同步草稿数据再读取快照，去掉 paired 模式每次保存创建的同步线程。两项改动一起测量，不能单独归因于日志标志或线程创建。重命名后的目录同步和远端条件均保留，仍有 [retire 的恢复窗口](retire.zh-CN.md)。实验名称 direct 与 O_DIRECT 无关，普通构建不启用。

48 组轮换已发布的 alpha.2、paired 和 direct。每种方式每组预热 3 次、测量 30 次，按从打开到关闭的总耗时第 29 位与 alpha.2 比较，以未舍入纳秒值判断。策略之间用同机对照。此前三次小文件实验中，直连 A 第 2 轮将 1 MiB 文件截断为空的 alpha.2 p95 在 61.9–79.8 ms，第 1 轮重写 4 KiB 的 alpha.2 p95 在 32.0–102.0 ms。随后 paired 实验中，alpha.2 自身就分别达到 256.9 和 198.1 ms。跨次运行的主机条件可能有明显差异。

## 如何读表

- Open 包括 FUSE 调度。Remote 到元数据和条件字节探针全部返回为止，Temp 表示私有 Editing 写入及持久化。Overlap 表示两者并行区间，含调度。Install 包含创建空草稿、日志重命名、目录同步和更新本地状态。Open other 为剩余耗时。只对截断打开做这项拆分。
- Draft 是准备阶段内的草稿同步。Prepare 覆盖远端检查以及读取、摘要和临时意图写入。Intent 包含安装 Sending，Cleanup 合计确认和清理。打开及 fsync 各自都有重叠的子区间，分位数不能相加。
- 最后一张表统计每种策略 36 个截断组各自最慢两个样本中的最大观测区间。草稿同步耗时不短于远端检查时从准备区间拆出，否则保留完整准备区间。打开并行段取较长分支并单列剩余耗时。墙钟计时包含调度，无法据此确定物理磁盘延迟或证明因果。

复测选择 native.yml 的 direct 套件。移除 --report-only 可执行 10% 门禁。

```bash
python3 -B lab/summarize_w16.py docs/w16/direct.jsonl.gz --direct --report-only \
  --run 52437029727 --commit 47804845a77ccf874ea441e99879d81ccf19cb7d | diff - docs/w16/direct.md
python3 -B lab/open_check.py | diff - docs/w16/open-tail.md
```

```bash
python3 -B lab/storage_check.py | diff - docs/w16/storage.md
# Linux x86_64 · W16_DIGEST + dist/packages
bash lab/w16.sh A storage smoke
bash lab/w16.sh proxy storage smoke
```
