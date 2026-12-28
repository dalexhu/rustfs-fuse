# W08 · 跨节点 S3 条件写

[English](README.md) · [规划](../v0.2.0-alpha.2.zh-CN.md) · [W07 布局](../w07/README.zh-CN.md) · [W09 挂载测试](../w09/README.zh-CN.md)

## 2026-12-28 验证结果

[单机对照](control.txt)通过 60 场双写竞争。[D1 实测](topology.txt)使用同一 Docker 宿主机上的四个 RustFS 1.1.0 进程，16 个 tmpfs 盘组成一个纠删码集合。六个节点对各通过 60 场。360 场均为一个 200、一个 412，未出现 409。首次 1,440 次 HEAD 和 1,440 次 GET 均与获胜请求一致。SDK 和网关均关闭重试。

[节点对统计](summary.md) · [本地逐场数据](races.jsonl) · [托管 x86_64 复跑](https://github.com/dalexhu/rustfs-fuse/actions/runs/52390309651)

顺序测试覆盖条件创建、重复创建、替换、过期覆盖，以及用另一节点 PUT 前的旧版本执行 DELETE。过期删除返回 412，新内容保持不变。用当前 ETag 删除返回 204，随后四个入口 GET 均为 404。同内容重写以及仅改元数据都沿用了旧 ETag，仅凭 ETag 相等无法区分这些修订。

## 方法

[纯 S3 探针](../../lab/w08.py)覆盖六个无序节点对、两种条件、三种请求组合，每组十轮，奇偶轮交换两端角色。P 表示 PutObject，M 表示已上传单个分片的 CompleteMultipartUpload。每轮使用新键和不同载荷。两端在最终请求前同步，创建使用 If-None-Match，替换使用相同的初始 If-Match。失败的分片上传会中止。先根据响应确定获胜端，再校验内容。

JSON 每行记录运行 ID、用例键、入口顺序、两端响应（状态、S3 错误码、ETag）、预期值、A 至 D 观测值、毫秒耗时和结论。观测值依次为 HEAD 和 GET 的 ETag、HEAD 长度、实际字节数与 SHA-256。校验器根据键名和获胜端重建预期内容。混合运行、缺项、重复、入口次序错误、双成功或首次读回过期均失败。只有同时出现一个 200 且读回一致时才接受 409。

## 无需 FUSE 的复跑步骤

使用隔离 Docker 主机，准备 [W07 所需工具](../w07/README.zh-CN.md)、Python 3 和 Bash。第一条命令构建 Debian 测试镜像。原单机对照还需 lab/Dockerfile 构建的 local/rff-m1:dev。

```bash
set -euo pipefail
docker build -t local/rff-w89:dev - < lab/Dockerfile.validation
docker build -t local/rff-m1:dev - < lab/Dockerfile
bash lab/s3.sh write-contract
out=$(mktemp -d)
RFF_TEST_IMAGE=local/rff-w89:dev bash lab/cluster.sh memory w08 >"$out/contract.log"
grep '^{"run":' "$out/contract.log" >"$out/races.jsonl"
python3 lab/summarize_w08.py "$out/races.jsonl"
```

离线检查样本可执行 `python3 lab/summarize_w08.py docs/w08/races.jsonl | diff - docs/w08/summary.md`。本轮结果只覆盖健康的单宿主机集群，不能推断多主机、故障期间或跨键原子性。
