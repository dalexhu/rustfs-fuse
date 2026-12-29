# W17 · 首次写入日志持久化

[English](dsync.en.md) · [上轮实验](wave.zh-CN.md) · [逐组与日志阶段对照](dsync-matched.md) · [完整测量](dsync.md) · [样本](dsync.jsonl) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52426388367) · [多轮稳定性](stability.zh-CN.md)

**2026-12-29 UTC 六组全部达标。** 相对各轮 PUT 对照，代理第 1 轮从 +10.564% 下降到 +8.889%，p95 为 512.305 ms，距上限还有 5.227 ms。代理第 2 轮为 +2.282%，直连 A 两轮分别为 −3.914% 和 −9.077%。N1 两轮均达标。含预热的 648 次保存均通过内容和未完成上传检查，六个环境已清理。本地回放与原生表格及样本文件逐字节一致。

代理第 1 轮首次日志合计 p95 相对同机 wave 从 10.001 降到 2.437 ms。但同次 wave 也已达标（相对 PUT +9.269%）。总 p95 相对 wave 只下降 0.348%，实际第 29 位样本中 fsync 占 509.690 ms。直连 A 第 2 轮日志 p95 则从 1.690 升到 3.002 ms。仍建议保留为可选实验，待多次复测，尤其是跨物理主机验证。

每次对 64 MiB 对象改写一个字节仍上传 5 MiB、服务端复制 59 MiB。相对 PUT 客户端上传量减少 92.19%，请求数由 4 次增至 9–10 次。此处没有测量服务端写放大。

lab-multipart 的 dsync 模式对符合实验条件的已有对象首次写入 Editing 时使用 O_DSYNC，临时文件写入包含数据和必要的长度信息。改动草稿前仍要完成重命名和目录同步。后续检查点、源和目标条件以及 wave 的恢复限制不变。日志失败仍会阻止编辑。

wave 和 dsync 都计时，Temp 包含序列化、打开和持久化写入，Install 包含重命名及目录同步。合计耗时先逐次相加再取分位数。日志计时位于 pwrite 内，PUT 对照未加日志计时。三个持久挂载点轮换六种顺序，每组每种方式保存 36 次，剔除 6 次预热。第 29 位覆盖 pwrite 到 fsync，不含初始打开、下载和关闭。原生构建早于[本地读写修复](../write-regression.zh-CN.md)。D1 共用单台主机及 tmpfs，D2 仍待验证。

复测选用 dsync 套件，添加 --require-budget 可执行门禁。

```bash
python3 -B lab/sparse_cost.py dsync docs/w17/dsync.jsonl --run 52426388367 \
  --commit b56a32368cbe343304aa07793960ac5fbb48568f | diff - docs/w17/dsync.md
python3 -B lab/edit_check.py | diff - docs/w17/dsync-matched.md
```
