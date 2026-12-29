# W17 · 三次独立双轮复测

[English](stability.en.md) · [首次实验](dsync.zh-CN.md) · [完整对照](stability.md) · [校验脚本](../../lab/stability.py) · [完整编辑周期](cycle.zh-CN.md)

**2026-12-29 UTC 共 18/18 组达标。** 含预热的 1,944 次保存均通过内容与未完成上传检查，18 个环境全部清理。dsync p95 相对整对象 PUT 在 N1 为 −44.972% 至 −22.728%，直连 A 为 −12.029% 至 +8.890%，代理为 −19.787% 至 +6.924%。最接近上限的是 52427886542 的直连 A 第 1 轮，388.273 ms 对 356.574 ms，距离上限约 3.958 ms。

同次 wave 也全部达标。dsync 仅有 8/18 组快于 wave，逐组配对变化中位数为 +0.137%。本次负载下延迟结果具有重复性，但没有足够证据支持更换默认日志方式。端到端延迟、服务端成本和恢复尚待完整验证，分块复制仍限实验使用。

## 方法

三次工作流均使用提交 `91f55b78c4077c2fc0dff822d1e48cdef8765954`，各自构建 lab-multipart 客户端。每条路径均在全新 RustFS 环境完成两轮。N1 为单节点，A 和代理分别为单机四节点 D1 直连与负载均衡。不同工作流在时间上可能重叠，无法据此推断长时间负载或 D2 的表现。

18 组各有三个持久挂载点，按六种顺序轮换 PUT、wave 和 dsync。每种方式对 64 MiB 文件的八个区块轮换执行 36 次单字节修改，剔除 6 次预热，取 30 次从写入到 fsync 耗时的第 29 位作为 p95。不含初始打开、下载和关闭。按整数纳秒逐组比较，每组均须不超过同组 PUT p95 的 110%。中位数仅用于汇总比例。不同实验的主机、内核和延迟可能有差异。

首次编辑按初始下载加实测上传计算，客户端正文为 69 MiB，相对 128 MiB 减少 46.09%，未计协议开销。单次上传降低 92.19% 至 5 MiB，服务端复制 59 MiB，每次请求数从 PUT 的 4 次增为 9–10 次。这些结果不能证明服务端成本、从打开到关闭的延迟和崩溃恢复等价。

## 证据

- [52427878629](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427878629) · [Table / 表格](repeat/52427878629.md) · [Samples / 样本](repeat/52427878629.jsonl)
- [52427883029](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427883029) · [Table / 表格](repeat/52427883029.md) · [Samples / 样本](repeat/52427883029.jsonl)
- [52427886542](https://github.com/dalexhu/rustfs-fuse/actions/runs/52427886542) · [Table / 表格](repeat/52427886542.md) · [Samples / 样本](repeat/52427886542.jsonl)

SHA-256 × 3  `0c420c6308e6d75702ccc2f83cd8edb3c2ab7b94afeadf180a9e84e5a7a2a0fc`

复测时运行 dsync 套件三次。每次用 lab/sparse_cost.py dsync 指定运行编号和提交，校验下载日志并打包样本。以下检查复算各表，核对尝试次数、样本顺序及环境编号。移除 --report-only 可执行门禁。

```bash
python3 -B lab/stability.py docs/w17/repeat --runs 52427878629 52427883029 52427886542 \
  --commit 91f55b78c4077c2fc0dff822d1e48cdef8765954 --report-only | diff - docs/w17/stability.md
```
