# W16 · 首次写入、目录同步与 PUT

[English](barrier.en.md) · [上轮](direct.zh-CN.md) · [原生验证](https://github.com/dalexhu/rustfs-fuse/actions/runs/52440128447) · [完整矩阵](barrier.md) · [分项分析](barrier-tail.md) · [原始样本](barrier.jsonl.gz)

**44/48 组达标，门禁未通过。** 4,752 次保存含 432 次预热。相对同机 direct，48 组总耗时 p95 变化中位数 −3.58%。上轮 A 短写和代理单字节的 4 KiB 超限分别降至 −23.23% 和 −18.55%，同机 direct 也达标。代理短写 4 KiB 第二轮仍超限，另有三组新增超限。以下均取总耗时第 29 位的实际保存。

|组合|相对 alpha.2|耗时归因|
|---|---|---|
|代理短写 4 KiB 第二轮|+69.79%|总计 189.08 ms，打开私有日志 168.47 ms，上游 PUT 10 ms|
|A 清空 4 KiB 第二轮|+90.76%|总计 119.67 ms，打开私有日志 98.17 ms|
|A 清空 1 MiB 第二轮|+15.58%|总计 285.20 ms，Editing 目录同步 249.46 ms|
|A 短写 1 MiB 第一轮|+25.03%|总计 47.82 ms，客户端 PUT 24.43 ms，上游响应 23 ms|

单字节首次临时日志的各组 p95 中位数从 0.619 升至 0.896 ms。1,440 次正式测量里，至少一次目录同步达到 10 ms 的有 71 次，其中 62 次上游响应也达到 10 ms。无法仅据共现认定因果。大多数慢 PUT 的耗时在上游等待，客户端 824 次达到 10 ms，上游 815 次达到 10 ms。不要放宽持久性或增加盲重试。

## 私有日志单变量复测

[运行记录](https://github.com/dalexhu/rustfs-fuse/actions/runs/52442081631) · [完整矩阵](buffered.md) · [分项分析](buffered-tail.md) · [原始数据](buffered.jsonl.gz)

第二轮实验 buffered 对 Prepared 临时文件改用普通写入再执行 fdatasync，替代 O_DSYNC。单字节写入的首次 Editing 仍使用 O_DSYNC，三次目录同步不变。轮换同机 alpha.2、barrier 与 buffered。初次调度 52441043056 未生成作业，使用同一提交重新调度，未合并两次结果。

最初三组相对 alpha.2 分别为 A 短写 −1.85%、代理单字节 −2.28%、代理短写 −14.18%。同机 barrier 也通过这三组。上一实验四组超限均达标，但新增五组，**43/48 通过**。相对同机 barrier，总 p95 变化中位数仅 −0.28%。临时记录达到 10 ms 的次数从 21 降至 14，目录同步达到 10 ms 的保存从 28 降至 24。

新增超限的第 29 位样本里，N1 两次清空各有 20.03 和 12.93 ms 花在临时日志，N1 重写上游 PUT 25 ms 占总计 33.65 ms 的大部分。A 单字节和重写分别有 23 和 21 ms 等待上游。两种日志策略都不能稳定消除超限。保留普通构建的现有实现，下一轮应在固定持久卷和稳定负载上重复同机对照。

```bash
python3 -B lab/summarize_w16.py docs/w16/buffered.jsonl.gz --buffered --report-only | diff - docs/w16/buffered.md
python3 -B lab/tail_analysis.py buffered | diff - docs/w16/buffered-tail.md
```

## 如何解读

Linux x86_64 临时运行器上轮换已发布的 alpha.2、同机 direct 和 barrier。每个组合预热 3 次、正式测量 30 次，按从打开到关闭的第 29 位对比 alpha.2。三条路由、四种操作、两种大小、两轮共 48 组。六轮安全验证单独运行。

barrier 在已有小对象首次非截断写入时以 O_DSYNC 写私有 Editing 文件，再改名并同步父目录。截断打开仍在远端检查期间准备私有日志。提交时并行同步草稿和准备 Sending 文件，二者成功且远端条件均通过后才安装意图。保留三次目录屏障、条件 PUT 和 [retire 的崩溃边界](retire.zh-CN.md)。这是组合实验，不能把全部差异归因于某个标志。

- 单字节场景的 Editing temp 包括序列化、创建、写入和同步。其余场景在截断打开时测量临时记录，可能与远端检查重叠。三个 dir 只统计各次目录 fsync 调用，已经包含在上层耗时内。
- PUT 是客户端调用耗时。Upstream header 和 full 是 Nginx 访问 RustFS 至收到响应头、完整响应的时间，按毫秒记录。它们包含传输和等待，不能单独定位服务端编码或磁盘耗时。基线没有客户端内部计时。
- 各阶段 p95 独立计算。归因表另取各实现总耗时第 29 位的同一次保存，不把不同样本的分位数相加。10 ms 只是诊断阈值，发布门禁为每组 +10%。

原生工作流选择 barrier。去掉 --report-only 可执行门禁。

```bash
python3 -B lab/summarize_w16.py docs/w16/barrier.jsonl.gz --barrier --report-only \
  --run 52440128447 --commit 025a85660068e74868466d922a00233f702f9202 | diff - docs/w16/barrier.md
python3 -B lab/tail_analysis.py barrier | diff - docs/w16/barrier-tail.md
```
