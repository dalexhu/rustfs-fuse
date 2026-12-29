# W17 · 合并读取与残留清理

[English](bulk.en.md) · [上轮](cycle.zh-CN.md) · [原生验证](https://github.com/dalexhu/rustfs-fuse/actions/runs/52439993289) · [完整矩阵](bulk.md) · [分项分析](bulk-cost.md) · [原始样本](bulk.jsonl)

**6/6 组完整编辑通过两项延迟门禁，72/72 个原生故障用例符合预期。** 共 792 次保存，含 72 次预热。每次保存的平均请求数从 dsync 的 75.87 降到 19.87。单节点两轮总 p95 为 977.66 和 907.10 ms，相对同机 alpha.2 降低 11.37% 和 17.04%，相对 PUT 降低 14.08% 和 17.95%。同机 dsync 也通过了两轮，因此尚不能断言上轮超限已永久消失。

四节点上，和原有分块策略 dsync 相比，CPU 时间中位数下降 37.22%～39.94%，网卡收发总量中位数下降 2.08%～2.21%。和同构建 PUT 相比，CPU 时间下降 16.53%～21.45%，接收量下降约 8.3%，发送量仍高约 24.7%，双向总量高 8.08%～8.24%。代理总 p95 降低 37.99%～39.06%。直连总 p95 降低 11.00%～17.78%，但 fsync p95 增加 21.70%～49.77%，收益主要来自重新打开。对保持文件描述符打开的程序需单独复测。保留实验开关。

原生测试有 18 个未完成上传。清理前预览，取消后复查，再执行一次得到 absent。拒绝、响应丢失和客户端终止后均验证远端内容与导出草稿。另在 [ARM64 隔离复测](cleanup.jsonl) 用最终目录锁和导出比对工具覆盖 36 个故障用例，9 次有残留时另外创建同键上传，均确认只取消目标上传，再清理对照项。8 个独立测试覆盖竞态、身份不匹配及异常清单等情况。

## 读写与成本

在隔离端点启用 lab-multipart 和 RFF_BATCH_READ=1。对至少 8 MiB 的暂存读取，每批最多两个 8 MiB 条件请求，逐段核对响应范围、长度和 ETag，失败丢弃暂存。普通读路径仍限制为 1 MiB。64 MiB 文件重开、改一字节、fsync、关闭，独立读取整个对象复验。与 dsync 相同，下载 64 MiB，上传 5 MiB，复制 59 MiB。单批读取缓存上限增加到 16 MiB。

同机轮换 alpha.2、强制 PUT、dsync 和 bulk。每种方法每组预热 3 次并实测 30 次。总 p95 必须分别满足相对 alpha.2 和 PUT 不超过 +10%。计数器范围沿用[上轮方法](cycle.zh-CN.md)。每次先汇总节点再取中位数。RX+TX 表示网卡双向处理量，内部流量会在两端计数。N1 使用共享回环，D1 使用同机四节点 tmpfs，无法代表物理集群。

## 孤立上传

实验仅限临时桶。停止挂载并用同一实验构建完成离线导出。在受信任的测试工作区内指定单个 inode 和键，默认只查。只有核实进程已退出且无需保留上传时才加 --apply。工具拒绝正在使用的目录、摘要或身份不匹配、完成状态不确定和分页未读完的清单。仅处理 parts 或 aborting，精确匹配键和上传 ID，取消后复查。不会修改远端对象、草稿或日志。清单中查无记录仅表示本次未发现残留，不能推断提交成功。工具依赖可信日志，不能处理缺失上传 ID 的孤立项。

原生工作流选择 bulk。加 --require-budget 执行门禁。

```bash
python3 -B lab/cycle_check.py docs/w17/bulk.jsonl --bulk \
  --run 52439993289 --commit 88b26a839703cac9b412f485293471627131d77c | diff - docs/w17/bulk.md
python3 -B lab/tail_analysis.py bulk | diff - docs/w17/bulk-cost.md
python3 -B lab/orphan_test.py
# W09 worker
python3 /lab/orphan.py "$stage" "$export_dir" "$inode" "$key"
python3 /lab/orphan.py "$stage" "$export_dir" "$inode" "$key" --apply
```
