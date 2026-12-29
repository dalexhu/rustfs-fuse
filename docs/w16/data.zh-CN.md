# W16 · 草稿数据同步

[English](data.en.md) · [上轮实验](retire.zh-CN.md) · [逐组对照](data-matched.md) · [完整阶段](data.md) · [样本](data.jsonl.gz) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52426384279) · [并行同步](paired.zh-CN.md)

**47/48 组达标，门禁未通过。** D1 直连 A 上轮两组均回到预算内。以各次实验的 alpha.2 为基准，1 MiB 文件第 2 轮单字节修改从 +83.24% 降至 −8.71%，第 1 轮短写从 +32.48% 降至 −33.20%。N1 和代理全部达标。含预热的 4,752 次保存均通过内容及流量检查，六轮安全验证通过，30 个环境完成清理。表格和解压后样本与原生结果逐字节一致。

新增超限为 A 第 1 轮 1 MiB 整体重写，89.53 ms 对 73.55 ms（+21.72%）。按总耗时排第 29 位的样本中，草稿同步 0.58 ms、打开 18.84 ms、安装日志 20.87 ms、PUT 38.70 ms。草稿同步自身的 p95 为 18.91 ms，来自另一个样本，不能直接相加各阶段分位数判断原因。

同构建的 retire 对照有两组超限。相对 retire，逐组配对 p95 变化的中位数分别为草稿同步 −0.21%、fsync +0.05%、总耗时 +0.18%。现有数据不足以证明普遍提速，保留为可选实验。

上轮直连 A 两组超限的第 29 位样本中，草稿同步耗时分别为 136.80 和 150.98 ms。lab-timing 的 data 模式对不超过 1 MiB 的草稿调用 sync_data，包含恢复数据所需的长度变化。读草稿、计算摘要、安装 Sending 和发出 PUT 之前仍须完成同步。恢复字节不依赖文件时间戳。日志、目录和确认流程沿用 retire，崩溃窗口相同。只同步数据也可能产生文件系统元数据开销。

48 组均在同一组内轮换 alpha.2、retire 和 data。每种方法预热 3 次，测量 30 次从打开到关闭的保存耗时。按未舍入纳秒值比较第 29 位与 alpha.2。对照表中的阶段变化相对同机 retire，历史实验使用不同运行器。原生性能构建早于[本地读写修复](../write-regression.zh-CN.md)。本次不覆盖 64 MiB 和跨物理主机。

复测选用 data 套件，移除 --report-only 可执行门禁。

```bash
python3 -B lab/summarize_w16.py docs/w16/data.jsonl.gz --data --report-only \
  --run 52426384279 --commit b56a32368cbe343304aa07793960ac5fbb48568f | diff - docs/w16/data.md
python3 -B lab/pipeline_check.py docs/w16/retire.jsonl.gz docs/w16/data.jsonl.gz --data | diff - docs/w16/data-matched.md
```
