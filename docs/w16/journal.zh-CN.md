# W16 · 本地写入日志

[English](journal.en.md) · [上轮并行准备](phases.zh-CN.md) · [配对表](journal.md) · [日志分解](journal-stages.md) · [样本](journal.jsonl.gz) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52411665907) · [预写意图与并发读取](pipeline.zh-CN.md)

**保留显式文件同步。** 72 组的配对变化中位数显示，O_SYNC 的日志阶段 p95 下降 1.61%（39 组下降），fsync p95 上升 0.34%，总耗时 p95 上升 1.45%。日志 p50 上升 0.84%。相对已发布的 alpha.2，9 组超过 10% 预算（N1 一组、直连 A 三组、代理五组），串行对照超标 8 组，重叠仅 4 组。7,128 次保存、6 轮安全验证、30 次环境清理均通过检查。最终性能门槛失败。本地复算表格和解压后的样本与运行器产物一致。

分解表末尾列出任一模式超标时，O_SYNC 总耗时第 29 位那次保存的实际阶段耗时。相对回退最大的是代理第二轮 4 KiB 文件改一个字节（+49.26%），132.67 毫秒中日志占 49.95 毫秒。同一场景第一轮仅 write 就用了 111.16 毫秒。直连 A 第一轮 4 KiB 整文件改写中，打开用了 118.64 毫秒，日志仅占 1.80 毫秒。慢样本分散在多个阶段。后续宜拆分临时文件写入、改名和目录同步，在独立存储上复测，再决定是否调整持久化方式。

## 实验变更

对照组将序列化记录写入新建私有文件，再调用 sync_all。实验组以 O_SYNC 打开文件，用 write_all 写入序列化缓冲区，省去显式文件同步调用。同步写入仍需等待。两条路径都保留 0600 独占创建、原子改名和目录同步。草稿同步、远端修改前持久化意图、确认及清理顺序均保留。临时文件已存在时拒绝覆盖。默认仍显式同步文件，实验需开启 lab-timing 并设置 RFF_SYNC_TRACE=journal。

每组轮换已发布的 alpha.2 和同一实验二进制的两种模式。两种实验模式均串行准备快照和远端检查。每种模式预热 3 次后计入 30 次。日志耗时在单次保存内先累加意图、确认和清理，再计算分位数，包含目录操作，不含草稿同步或 fsync 前的工作。汇总取各组中位数，变化率也先配对计算再取中位数。发布门槛单独按每组总耗时 p95 与 alpha.2 比较。

本地 Linux ARM64 测试覆盖临时文件冲突、N1 截断、并发冲突和崩溃恢复。杀进程不能模拟物理掉电。新运行见 [W16 说明](README.zh-CN.md)。去掉 --report-only 可执行 10% 门槛。

```bash
python3 -B lab/summarize_w16.py docs/w16/journal.jsonl.gz --journal --report-only \
  --run 52411665907 --commit 5a4fc89817cd1a570ed5c2a88dfa94f0c83c6114 | diff - docs/w16/journal.md
python3 -B lab/write_diagnostics.py journal docs/w16/journal.jsonl.gz | diff - docs/w16/journal-stages.md
```
