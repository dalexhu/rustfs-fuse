# W07 · D1 隔离集群

[English](README.md) · [规划](../v0.2.0-alpha.2.zh-CN.md) · [原生运行记录](https://github.com/dalexhu/rustfs-fuse/actions/runs/52387473803) · [Linux CI](https://github.com/dalexhu/rustfs-fuse/actions/runs/52387471605)

2026-12-28，托管 x86_64 Linux 运行器在同一台主机上完成三轮集群创建和销毁。管理接口确认四个 RustFS 进程在线，属于同一个纠删码集合。每轮重新创建 Docker 网络、凭据、桶及隔离存储。作业先复跑 [W06 单机基线](../w06/README.zh-CN.md)，再执行 D1。

| 模式 | 每节点存储 | 实测布局 | 轮次 |
| --- | --- | --- | --- |
| memory | 四个独立 tmpfs，每个上限 512 MiB | 16 盘在线，标准校验分片数 4 | 连续 2 轮 |
| volumes | 一个 Docker 卷 | 4 盘在线，标准校验分片数 2 | 1 轮 |

RustFS 1.1.0 拒绝同一节点上共享底层设备的四个 Docker 卷。保留了这项检查。十六盘布局使用易失文件系统，容器停止即丢失数据。后续需要在同轮运行中重启节点时，应选用卷模式。脚本退出时会删除本轮测试卷。两种布局均共享物理故障域。管理接口提供校验分片和集合大小，实际读写仲裁阈值留待 W10 故障测试确认。

每轮由四条固定路由和代理入口轮流写入随机标记，每次从全部五个入口读回比对。每轮 25 次，托管环境共 75 次，全部通过。另用 SDK 从 B 写入、C 读回并在代理入口核对。路由日志确认四个不同后端，代理实际访问了全部四个。清理后按标签检查容器、卷和网络均无残留。D1 本轮只验证 S3 路径，W08 先验证跨节点条件写竞争，W09 再测分布式 FUSE 写入。多主机 D2 尚未验证。

[托管环境拓扑与路由](cluster.txt) · [本地轮次](local.txt) · [单机回归](standalone.txt)

本地 ARM64 Docker 另跑一轮卷模式和连续两轮内存模式，Debian 探针使用模拟 amd64 环境。调整后的测试脚本也通过原有 15 项单机发布包检查。原生架构验收以托管环境结果为准。

## 复跑

准备一次性 Docker 主机，安装 Bash、curl、OpenSSL、jq、MinIO mc，确保能下载镜像和 Debian 软件包，并留足四个 RustFS 进程使用的内存。从仓库根目录执行。

```bash
set -eu
bash lab/cluster.sh memory
bash lab/cluster.sh memory
bash lab/cluster.sh volumes
```

[cluster.sh](../../lab/cluster.sh) 固定 nginx 摘要，读取 [s3.sh](../../lab/s3.sh) 中的 RustFS 镜像摘要。宿主机仅映射随机环回端口。网关网络命名空间内使用 `RFF_LAYOUT=D1`，A 至 D 对应 9101 至 9104，proxy 对应 9105。前四条路由各固定转发到一个节点，代理轮流转发。nginx 保留 Host 并关闭缓存和上游自动重试。标记测试使用限定到实验桶的账号。

D1 的[路由选择](../../lab/lab_routes.py)默认为 `RFF_MOUNT=proxy`、`RFF_WRITER=B`、`RFF_READ=C`。故障代理转发至挂载路由，只读挂载脚本沿用相同映射。未指定布局时保留单机 127.0.0.1:9000，未知路由直接拒绝。
