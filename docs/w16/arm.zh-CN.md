# W16 · Linux ARM64 · 首次写日志与目录同步

[English](arm.en.md) · [复算表](arm.md) · [原始数据](arm.jsonl.gz)

## 首轮

[上轮 x86_64 复测](barrier.zh-CN.md)新增的五组超限，在 Linux ARM64 工作容器可写层上有四组回到 +10% 以内。对照为从 v0.2.0-alpha.2 标签重新编译的本地二进制。原生门禁仍未通过。表中 Cell 仅对应历史轮号，不表示在本地对每组跑了两轮。

- N1 清空 1 MiB、重写 4 KiB 的总 p95 相对 alpha.2 分别为 −27.04% 和 −13.93%。清空 4 KiB 仍为 +10.20%，第 29 位保存的 PUT 占 25.36/47.83 ms，Sending 和退役两次目录同步合计 9.16 ms。首次目录同步 p95 从 buffered 的 3.31 降至 1.81 ms，首次临时日志 p95 却从 4.01 升至 7.75 ms。
- A 单字节编辑 1 MiB、重写 4 KiB 分别为 −22.36% 和 −43.29%。单字节首次日志 p95 从 2.58 降至 1.95 ms，目录同步从 3.56 降至 1.10 ms。五组首次目录同步 p95 均比同机 buffered 低，首次临时日志仅两组更低。

## 方法与边界

linked 仅在 lab-timing 下启用。首次 Editing 在暂存文件系统内使用 O_TMPFILE，写入私有记录并执行 fdatasync。截断打开时仍与远端授权并行。安装阶段用 linkat 从进程自身文件描述符链接到目标，遇到已存在意图拒绝覆盖，再对父目录执行 fsync。Sending 仍走临时文件与原子改名。三次目录屏障、条件写和[退役时的恢复限制](retire.zh-CN.md)不变。该实验需要支持匿名文件链接的 Linux 文件系统和可访问的 /proc/self/fd。依赖缺失时实验失败，普通构建不受影响。

每组轮换 alpha.2、buffered、linked，各 3 次预热和 30 次实测。表中毫秒按各列独立取第 29 位。每次保存复验对象内容和请求计数。单节点和同机四节点直连分别验证拒绝读取、共享描述符、空文件、冲突、容量、元数据和崩溃后离线导出。首次脚本在完成四份日志和清理后因运行期间编辑而返回语法错误。日志已独立复算，后续卷实验使用修正后的脚本。

## 独立卷与扩样

[独立卷复测](volume.md) · [样本](volume.jsonl.gz) · [单节点扩样](extended.md) · [扩样数据](extended.jsonl.gz)

使用相同二进制，将三种方法的临时目录一起放入专用 Docker Btrfs 卷。五组里仍是 4 KiB 清空超限，+16.63%。其总 p95 样本 48.99 ms 中 PUT 占 31.92 ms。A 单字节首次日志 p95 相对 buffered 从 4.89 降至 1.97 ms，首次目录同步从 1.41 降至 1.14 ms。其余四组在卷上都未复现首次目录同步优势。两个环境各 495 次保存、各两轮安全检查。独立卷仍在同一台机器上。

单独重测 N1 清空 4 KiB，每种方法每种介质 3 次预热、120 次正式保存，按总耗时第 114 位比较。linked 在可写层和卷上分别比 alpha.2 快 27.06% 和 11.88%，但 buffered 也分别快 29.37% 和 25.38%。按时间切为四个连续的 30 次窗口后，卷上第二个窗口仍慢 91.51%。该窗口第 29 位保存共 99.74 ms，其中 PUT 50.99 ms，上游等待 49 ms。短窗口回退仍会出现。此次仅保留实验路径，不切换默认策略。

## 本地复现

仅用于本地 ARM64 对照。需要 Docker、Linux FUSE、Cargo、Git 标签和隔离实验环境。使用发布优化配置编译。复算已保存的样本只需执行最后三行。新运行的日志保存在 dist/arm，打包时用 --pack 并另存已有数据。

```bash
docker build -t local/rff-m1:dev -f lab/Dockerfile lab
docker build -t local/rff-editor:dev -f lab/Dockerfile.editor lab
bash lab/arm_build.sh
bash lab/arm_latency.sh w16
bash lab/arm_latency.sh volume
bash lab/arm_latency.sh extended
python3 -B lab/arm_replay.py volume | diff - docs/w16/volume.md
python3 -B lab/arm_replay.py extended | diff - docs/w16/extended.md
python3 -B lab/arm_replay.py w16 | diff - docs/w16/arm.md
```

计时包摘要见复算表。后续加入测试并格式化源码后，构建脚本在独立目录中重建成功，实验包 SHA256 为 `ad6a0aed7b684d661c00967f4edec01d3188a25cd86f8799b0779c70fb491178`。与计时包不同，重建包随后完成了[单独复测](../arm-confirm/README.zh-CN.md)。alpha.2 对照摘要一致。
