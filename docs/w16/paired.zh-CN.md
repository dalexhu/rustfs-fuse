# W16 · 草稿和临时意图并行同步

[English](paired.en.md) · [上轮回退](data.zh-CN.md) · [逐组对照](paired-matched.md) · [测量表](paired.md) · [样本](paired.jsonl.gz) · [原生验证](https://github.com/dalexhu/rustfs-fuse/actions/runs/52428473229) · [打开尾延迟](direct.zh-CN.md)

**2026-12-29 UTC 复测 46/48 组达标，暂不采纳并行同步。** 上轮直连 A 第 1 轮 1 MiB 整体重写相对各次 alpha.2 从 +21.72% 变为 −45.92%，本次为 173.36 ms 对 320.58 ms。同次 data 也达标（−30.72%），单次结果无法证明该问题已稳定解决。

直连 A 新增两组超过 10% 预算。第 2 轮将 1 MiB 文件截断至空为 313.90 ms 对 256.93 ms（+22.17%），总耗时第 29 位样本中打开占 287.54 ms。第 1 轮 4 KiB 整体重写为 268.82 ms 对 198.07 ms（+35.72%），第 29 位样本中草稿同步占 208.77 ms。对应 data 对照也超限（+18.75% 和 +28.83%）。N1 和代理全部达标。

相对 data，配对 p95 变化中位数为草稿同步 +11.97%、fsync +0.68%、总耗时 +2.67%。建议保留两道持久化屏障，分别定位打开和本地存储阻塞。含预热的 4,752 次保存全部通过正确性和流量检查，六轮安全验证全部通过，30 个矩阵环境清理完成。汇总只因延迟门禁失败。本地回放与原生表格和解压后样本逐字节一致。

[第一次调度](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427875595)显示零作业，取消时返回 HTTP 409。在获取任何样本前已选定同一提交的替代运行，仅计入后者。

## 实现和安全边界

上轮 1 MiB 整体重写在总耗时第 29 位的样本中，安装意图用了 20.87 ms，PUT 用了 38.70 ms。本次调整 PUT 前的本地处理，保留 PUT 和目录同步语义。利用 FUSE 串行处理编辑的约束，先读取稳定草稿并计算摘要，再并行同步草稿和私有 Sending 文件。两项同步和远端检查都成功后，才替换 Editing 并同步目录。存储较快时，额外线程的成本可能超过节省的时间。

paired 仅用于 lab-timing、同键已有对象且原文件与草稿均不超过 1 MiB。它沿用 [retire 的崩溃恢复边界](retire.zh-CN.md)。测试注入草稿同步 ENOSPC 后，原记录保留、临时记录清除。Linux ARM64 通过真实挂载验证了安全用例和两种大小的整体重写。未模拟物理断电。

[x86_64 回归作业](https://github.com/dalexhu/rustfs-fuse/actions/runs/52428473229/job/162182992354)在 N1 上使用计时构建的 serial 模式。边遍历边删除清掉全部 600 个对象。64 MiB 覆盖写入限速每秒 5,000,000 字节，fsync 在 14.21 秒完成，远端逐字节匹配。命名冲突时拒绝挂载并指出键名。[日志摘录](native-regression.txt)包含清理结果。候选归档仍待验证。

## 范围与复算

同组轮换已发布的 alpha.2、同一构建的 data 和 paired，每种方式剔除 3 次预热，比较 30 次从打开到关闭的保存中第 29 位与同组 alpha.2 p95 的 110%，使用未舍入的整数纳秒。分阶段变化相对同次 data，历史实验使用其他运行器。本次未覆盖 64 MiB 或 D2。复测选择 paired 套件。移除 --report-only 可执行门禁。

```bash
python3 -B lab/summarize_w16.py docs/w16/paired.jsonl.gz --paired --report-only \
  --run 52428473229 --commit 91f55b78c4077c2fc0dff822d1e48cdef8765954 | diff - docs/w16/paired.md
python3 -B lab/pipeline_check.py docs/w16/data.jsonl.gz docs/w16/paired.jsonl.gz --paired | diff - docs/w16/paired-matched.md
```
