# W16 · 小文件提交确认后的日志清理

[English](retire.en.md) · [上轮六组回退](pipeline.zh-CN.md) · [逐组对照](retire-matched.md) · [完整分阶段结果](retire.md) · [样本](retire.jsonl.gz) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52424800211) · [草稿同步](data.zh-CN.md)

**46/48 组达标，门禁仍未通过。** 2026-12-29 UTC 原生复测中，上轮六组回退均回到预算内，其余 42 组中新增两组超限，均为 D1 直连 A、原文件 1 MiB。N1 和代理各 16 组均达标。同次运行的 eager 对照有四组超限。以 eager 为基准，48 组配对 p95 变化的中位数为确认加清理 −61.77%、fsync −3.67%、总耗时 −2.91%。直连 A 的总耗时变化中位数为 +9.36%。主机差异与尾延迟波动使我们无法将所有达标项归因于改动。

第 2 轮单字节修改的总 p95 从 92.90 升到 170.22 ms（+83.24%），第 1 轮短写从 133.28 升到 176.58 ms（+32.48%）。在总耗时排第 29 位的两个样本里，草稿同步分别占 136.80 和 150.98 ms，确认加清理各不足 0.5 ms。下一步应测量草稿回写，保留 PUT 前的持久化屏障。

含预热的 4,752 次保存和六轮安全验证均通过正确性检查，30 个环境均完成清理。原生汇总因延迟门禁失败。本地回放的表格和解压后样本均与原生结果逐字节一致。

## 恢复边界

上轮三组超预算样本按总耗时排序后，第 29 个样本在确认阶段花了 65.6–210.7 ms。retire 模式保留已落盘的 Sending，直到条件 PUT 返回强 ETag。对于原大小和新大小均不超过 1 MiB 的同键已有对象，客户端随后在内存中标记确认，直接删除日志并同步目录后才返回成功，省去单独替换并持久化 Confirmed 的过程。重命名、新建和响应未知的 PUT 不走这条路径。

若目录同步前崩溃，可能只剩没有确认 ETag 的 Sending，也可能没有日志。须独立核对远端状态，客户端不会自动重试。清理出错时保存失败，并尽力重新持久化确认记录。Linux ARM64 测试覆盖无效确认和模拟清理失败后的记录恢复，尚未验证断电行为。该模式仅用于 lab-timing 实验。

## 测量方法

各路由、操作、轮次和大小分别轮换已发布的 alpha.2、eager 和 retire。每种模式剔除 3 次预热，用 30 次从打开到关闭的保存耗时中第 29 位作为 p95，按未舍入的纳秒值与同组 alpha.2 比较。逐组表中阶段变化以同一构建的 eager 为对照。先逐次相加 ack 和 finish 再取分位数，retire 中两者对应删除日志和同步目录。跨轮实验主机不同。本次未覆盖另 24 组大文件和跨物理主机 D2。

复测选择 native.yml 的 retire 套件。链接中的临时分支用 small 套件选择了 retire。移除 --report-only 可执行 10% 门禁。

```bash
python3 -B lab/summarize_w16.py docs/w16/retire.jsonl.gz --retire --report-only \
  --run 52424800211 --commit 0b3af7a8c2219072277371223ca9bfae6e5daa48 | diff - docs/w16/retire.md
python3 -B lab/pipeline_check.py docs/w16/small.jsonl.gz docs/w16/retire.jsonl.gz --retire | diff - docs/w16/retire-matched.md
```
