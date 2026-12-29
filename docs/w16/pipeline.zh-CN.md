# W16 · 远端检查期间预写日志

[English](pipeline.en.md) · [上轮九组回退](journal.zh-CN.md) · [逐组追踪](matched.md) · [完整结果](pipeline.md) · [样本](pipeline.jsonl.gz) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52420830305) · [确认后清理](retire.zh-CN.md)

**完整复测中，原 9 组有 8 组回到预算内。** 代理第二轮的 4 KiB 短写仍超标（相对 alpha.2 为 +13.64%）。另有 5 组新增，合计 6/72，均为 1 MiB 及以下文件。全部组相对串行对照的 p95 配对变化中位数分别为准备加意图 −8.29%、fsync −3.68%、总耗时 −2.40%。7,128 次保存的内容及流量检查和 6 轮安全测试通过，完整性能门槛未过。

代理仍超标的那组中，总耗时第 29 位的样本为 45.1 毫秒，PUT 占 19.2 毫秒。直连 A 新增回退最严重的一组（覆盖 1 MiB 文件写入 4 KiB，+222.92%），242.2 毫秒中有 207.9 毫秒用于本地清理。同组最慢样本仅打开就用了 394.3 毫秒。慢样本涉及不同阶段，无法归结为单一原因。

## 小文件追加复测

[原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52423526206) · [48 组结果](small.md) · [与最初日志实验匹配](small-matched.md) · [样本](small.jsonl.gz)

对 1 MiB 及以下文件，eager 在截断检查期间预写私有 Editing 临时记录，只有检查成功才允许安装。普通打开时并行发送一次条件读取和只读检查。被拒绝的打开可能已有正文传输，但全部条件通过前不写入暂存、不向用户暴露。这轮仅测 4 KiB 和 1 MiB，排除全部 24 组大文件，其中包括最初 9 组回退中的一组。复测使用 small 套件，w16 仍执行完整 pipeline 矩阵。

本轮覆盖的原 8 组小文件回退全部回到预算内，包括代理第二轮短写（相对 alpha.2 为 −40.24%）。另有 6 组超过 10%，每条路径各两组。直连 A 第二轮的 4 KiB 整文件改写在 pipeline 和 eager 两次实验中均超标。相对同一构建串行对照，打开、准备加意图、fsync、总耗时的 p95 配对变化中位数分别为 −8.55%、−23.34%、−6.35%、−8.10%。4,752 次保存和 6 轮安全检查均通过正确性验证，性能门槛仍有 6/48 未通过。两轮原生表格和解压样本均与本地复算一致。

**两种模式保持实验状态。** 两份矩阵不能拼成一次发布验收。超标位置发生变化，串行对照波动也很大。建议在固定主机上优先复测连续超标的直连 A 整文件改写，分别跟踪目录同步、远端 PUT 和前置检查，再决定是否调整默认行为。

## 改动与保护

实验恢复显式文件同步。同键写入时，只读命名空间和对象检查与草稿同步、读取、哈希、独占创建并同步私有 Sending 临时记录并行。此时仍以持久化的 Editing 记录为准。两侧均成功才允许替换记录、同步目录，再发条件修改。放弃预写时仅尝试移除本次创建的临时文件。保留确认及最终目录同步，改名保持串行。

需要填充已有对象草稿时，最多并发四个 1 MiB 条件读取，均绑定原 ETag。逐个检查范围和长度，按原偏移写入，失败则丢弃不完整的暂存文件。成功请求数和字节量不变。符合条件的截断仍跳过旧正文。实验需启用 lab-timing 并设置 RFF_SYNC_TRACE=pipeline。

## 统计口径

72 组各轮换已发布的 alpha.2、串行对照和候选方案，每种先预热 3 次再测 30 次。10% 门槛使用同组 alpha.2 和候选的端到端最近秩 p95。逐组按路径、操作、轮次和大小匹配，前后两次实验各用自己的运行器及 alpha.2 对照。clear 表示本轮未再超标，persistent 表示仍超标，new 表示新增，pass_both 表示两次均未超标。单次恢复不能证明永久解决，新增也计入门槛。

打开、准备加意图、fsync 和总耗时的变化均相对同一构建的串行对照。部分意图工作已移入准备阶段，应先在每次保存内相加，再计算 p95，不能直接比较两版的独立意图时间。阶段汇总取各组变化率中位数。Linux ARM64 本地测试覆盖放弃预写、临时记录冲突、并发修改、离线恢复和大文件单字节改写。终止进程不能模拟物理掉电。

重跑见[原生矩阵说明](README.zh-CN.md)。以下在仓库根目录复算，去掉 --report-only 执行性能门槛。

```bash
python3 -B lab/summarize_w16.py docs/w16/pipeline.jsonl.gz --pipeline --report-only \
  --run 52420830305 --commit 8a5f3ea60bf69358789a0289cc5bc4a89b537bfc | diff - docs/w16/pipeline.md
python3 -B lab/pipeline_check.py docs/w16/journal.jsonl.gz docs/w16/pipeline.jsonl.gz | diff - docs/w16/matched.md
python3 -B lab/summarize_w16.py docs/w16/small.jsonl.gz --small --report-only \
  --run 52423526206 --commit fba266e5e60dec09ab2d462a129461e526192751 | diff - docs/w16/small.md
python3 -B lab/pipeline_check.py docs/w16/journal.jsonl.gz docs/w16/small.jsonl.gz --small | diff - docs/w16/small-matched.md
```
