# 本地 ARM64 验证 · 空文件同步与分块对齐

[English](README.md) · [性能表](fuse.md) · [样本](fuse.jsonl.gz) · [服务端分析](storage.zh-CN.md) · [客户端摘要](clients.sha256) · [上轮发布评估](../arm-stability/release.zh-CN.md)

## W16 单节点

[上轮](../arm-stability/README.zh-CN.md)的 +12.95% 是同一程序在相同空文件分支上的差异。保留 linked 与 early 两个同路径对照。新增 pool 仅在本地实验挂载、已有小对象截空、linked 模式下启用。将空草稿 fdatasync 与私有 Sending 准备分别交给已有的 Tokio 阻塞任务池，同时执行远端检查，避免每次新建线程。所有任务都结束、结果都成功才可安装 Sending。目录屏障、条件 PUT 及恢复流程保持原样。

本地 Linux ARM64 Docker 单节点，暂存使用 Btrfs 卷，每轮独立集群。真实 FUSE 将已有 4 KiB 文件截为空。每种方法预热 3 次，再测 60 次。每 6 组覆盖所有顺序。每次核验零正文下载、空对象提交、三次目录同步及读回。另有 3 个独立安全回归集群覆盖权限、替换、删除、配额、描述符与中断恢复。

- 三轮 pool 相对 linked 的 fsync p95 变化为 −17.46%、+5.88%、+4.60%，完整保存为 −13.54%、+7.23%、+8.46%。两项每轮都在 +10% 内。合并后 fsync 从 20.92 降至 19.72 ms，完整保存从 29.26 降至 26.69 ms，准备阶段从 6.00 降至 5.51 ms，PUT 从 11.70 降至 11.57 ms。各阶段分位数不能相加。
- pool 在 180 次配对中仅有 80 次完整保存更快。每轮按 6 个连续配对为一块，轮内有放回抽样 2,000 次，种子 42。fsync p95 相对变化的中间 95% 为 −17.46% 至 +7.16%，同路径 early 对照为 −15.58% 至 +35.81%。这是本机样本的敏感性检查。上轮超预算现象已在本轮候选上消除，但无法确定稳定加速，也不能把原差异全部归因于线程创建。

## W17 分布式写入

使用单机 4 节点 × 4 个 tmpfs 盘，直连 A。每轮 3 次预热、30 次交替配对。编辑 64 MiB 文件中的 1 B，每次打开、改写、同步、关闭后在计时外完整读回，并检查残留。两组均保留一份干净草稿并重验权限和版本。冷启动下载 64 MiB，命中不下载正文。park 上传 5 MiB、复制 59 MiB，aligned 对齐到 8 MiB 边界，上传 8 MiB、复制 56 MiB。仅当所有改动位于同一块时才采用对齐窗口。未放松条件提交。

三轮合并后，节点 CPU 中位数从 463.00 降至 460.82 ms（−0.47%），分轮变化为 −0.15%、+1.72%、−0.62%。四节点 RX+TX 从 226.05 降至 224.49 MiB（−0.69%）。收发总量计入内部传输两端及客户端流量，不能当作物理链路字节或落盘量。完整编辑 p95 增加 3.09%，fsync 增加 3.53%。峰值进程内存从 41.38 增至 43.72 MiB。

末块子集（12 对）从 13 个请求降至 12 个，CPU 中位数从 502.28 降至 483.32 ms，但完整编辑中位数从 195.24 升至 203.63 ms。其他位置（78 对）CPU 略升。每次多上传 3 MiB，且 CPU 改善不稳定，保留 5 MiB 实验基准。此次不修改默认整对象 PUT。

前三轮客户端将未开启的跟踪开关误拼为 RFF_window_TRACE。恢复 RFF_WINDOW_TRACE 后重新构建，另跑一轮 30 对，表中 confirm 独立统计。收发量下降 0.66%，CPU 下降 0.59%，完整编辑 p95 增加 5.22%。四轮共通过 48 个故障用例，覆盖复制、上传、完成和中止时的拒绝、丢响应与客户端终止。12 个预期残留均按日志匹配并清除，同键无关上传得到保留。

实验均未进入默认路径。本轮未覆盖原生 x86_64、跨物理机 D2、掉电或完整候选包验收。维持 alpha.3 暂缓发布。

## 复算与复测

第一段离线校验原始数据。第二段供新工作区使用，需[本地实验环境](../w17/arm.zh-CN.md)、ARM64 Linux、FUSE、strace。将 alpha.2 基准、lab-timing 与 lab-multipart 的 release 可执行文件分别放在 dist/trim/packages 下，命名为 base、w16、w17。dist/confirm/packages 放入 base 和最终 w17。当前代码两处均可用修正版，归档摘要仅用于核对原始运行。新测量请单独保存，避免覆盖历史数据。

```sh
python3 -B lab/arm_trim.py | diff - docs/arm-trim/fuse.md
python3 -B lab/arm_roles.py | diff - docs/arm-trim/roles.md
python3 -B lab/arm_trim_test.py
```

```sh
set -e
bash lab/arm_trim.sh
bash lab/arm_trim.sh --confirm
mkdir -p dist/costs
for n in 1 2; do
  RFF_ROLES=1 bash lab/cluster.sh single N1 storage "$n" costs >"dist/costs/single-$n.log" 2>&1
  RFF_ROLES=1 bash lab/cluster.sh volumes A storage "$n" costs >"dist/costs/volumes-$n.log" 2>&1
done
```
