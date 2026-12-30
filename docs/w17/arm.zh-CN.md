# W17 · Linux ARM64 · 直连提交与网络成本

[English](arm.en.md) · [复算表](arm.md) · [原始数据](arm.jsonl.gz)

**保留 5 MiB 上传时，直连 fsync p95 两轮分别下降 6.93% 和 20.68%。** 相对同机 bulk，wide 的总 p95 从 341.98 降至 302.96 ms、从 284.44 降至 270.25 ms。第二轮打开 p95 从 65.12 增至 80.96 ms。不要把端到端收益外推到打开阶段。

四节点 CPU 时间中位数下降 2.10% 和 2.44%。网卡收发总量从 387.44 和 387.64 MiB 分别降至 386.91 和 386.97 MiB，降幅仅约 0.14% 和 0.17%。每次少 4 个条件读取请求，客户端仍下载 64 MiB。两轮不足以证明网络收益稳定。

整对象对照 whole 的收发总量约 353.69 MiB，比 bulk 低约 8.7%，但客户端上传从 5 增至 64 MiB，进程峰值内存超过 100 MiB。其 fsync 第一轮慢 3.00%，第二轮快 6.73%。保留分块方案作为实验，不自动切换策略。

## 方法

每轮都新建同机四节点、16 个 tmpfs 卷的 RustFS 集群，直连节点 A。轮换三种方法，分别预热 3 次、实测 30 次，共 198 次保存。每次重新打开独立的 64 MiB 对象、修改一个字节、同步并关闭。在计时外通过独立端点逐字节核对并检查未完成上传。

- bulk 是[上轮分块策略](bulk.zh-CN.md)，每批并行读取两个 8 MiB 区间。
- wide 每批读取一个 16 MiB 区间，保持 16 MiB 批量上限，逐段校验长度、范围及 ETag。串行 FUSE 回调中并行执行草稿同步和完整摘要计算。两者和远端检查都成功后才能安装 Sending，再上传 5 MiB 并复制 59 MiB。
- whole 复用 wide 的读取与并行准备，使用有条件的整对象 PUT。基准没有运行 alpha.2 客户端，表中基线摘要仅标识工作环境。

表内时间为毫秒，打开、fsync 和总耗时分别取第 29 位。CPU 和网卡计数器按每次保存先汇总四个节点再取中位数。RX+TX 会在内部传输两端分别计数。两轮各验证 12 个分块故障用例，均通过，6 个残留上传按日志身份清理，未影响同键对照上传。未验证物理盘和跨主机网络。

## 本地复现

仅用于本地 ARM64 对照。需要 Docker、Linux FUSE、Cargo、Git 标签和隔离实验环境。使用发布优化配置编译。复算已保存的样本只需执行最后一行。新运行的日志保存在 dist/arm，打包时用 --pack 并另存已有数据。

```bash
docker build -t local/rff-m1:dev -f lab/Dockerfile lab
docker build -t local/rff-editor:dev -f lab/Dockerfile.editor lab
bash lab/arm_build.sh
bash lab/arm_latency.sh w17
python3 -B lab/arm_replay.py w17 | diff - docs/w17/arm.md
```

计时包摘要见复算表。后续加入测试并格式化源码后，构建脚本在独立目录中重建成功，实验包 SHA256 为 `2cc9717761c361d5669119079e2b4658256995a6746e1abfe113c352836e58c9`。与计时包不同，重建包随后完成了[单独复测](../arm-confirm/README.zh-CN.md)。alpha.2 对照摘要一致。
