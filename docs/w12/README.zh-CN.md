# W12 · 跨主机预检与部署演练

[English](README.md) · [Alpha.3 计划](../v0.2.0-alpha.3.zh-CN.md) · [本地记录](local.json)

**D2 等待分配主机。** 2026-12-28（UTC）完成清单与证据校验工具测试，并在本机同一个 ARM64 Docker 环境完成两次 D1 部署演练。未连接独立测试主机，未注入物理主机故障，没有 D2 读写结果。W13、W14 须等操作人员核实 D2 后再启动。

| 检查 | 结果 |
| --- | --- |
| Python 离线测试 | 十项通过，覆盖两种部署方式、虚拟机共用或更换宿主机、模拟 Linux 和 TLS 观测、清单复用、权限不全、时钟偏差、卷不匹配、证据缺失、清理残留和脱敏 |
| D1，RustFS 1.1.0 | 两个独立集群，各有四个在线节点，一个四盘纠删码集合，标准校验分片数为 2 |
| 每轮路由 | 写入五个标记，25 次读回相符，四个直连后端各不相同，代理覆盖四个后端。模拟 amd64 环境下的 SDK 探针经 B 写入，经 C 和代理读回 |
| 清理 | 两轮均报告清理完成，按两个运行标签独立复查，Docker 容器、卷和网络残留均为零 |
| 负例 | 重用同一日志、删除清理行、代理仅剩一个后端、使用未分配清单均被拒绝 |

## 本地 D1 对照

在一次性本地 Docker 环境准备 Python 3.11 及以上版本和 [W07 依赖](../w07/README.zh-CN.md)。先确认当前 Docker 上下文。[cluster.sh](../../lab/cluster.sh) 每次生成新凭据、网络和容器卷，退出时按标签清理本次资源。控制端通过环回地址检查直连和代理路由。原始日志可能含私有地址，仅在忽略的 dist 目录保留，公开时使用过滤后的摘要。

```bash
set -euo pipefail
umask 077
python3 -B lab/w12_test.py -v
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w12.XXXXXXXX")
for n in 1 2; do
  bash lab/cluster.sh volumes >"$work/cycle$n.log" 2>"$work/cycle$n.err"
done
python3 -B lab/w12_check.py d1 "$work/cycle1.log" "$work/cycle2.log"
```

## 部署方式

| `placement` | A–E 五台主机 | 通过后可以说明 |
| --- | --- | --- |
| `physical` | 五台独立物理机 | 物理服务器上的跨主机行为 |
| `vm` | 五台 KVM 或 VMware 虚拟机，各在不同的物理宿主机上 | 跨物理宿主机的虚拟机行为，汇总范围标为 `D2_VM_OPERATOR_RECORDS_ONLY` |

使用 `vm` 时，专属指虚拟机及其实验卷，宿主机可以运行其他业务。虚拟机自身无法得知所在宿主机，归属必须由操作人员从宿主机侧读取。强制关闭虚拟机时，宿主机和磁盘控制器的缓存仍在，不能代替物理断电测试。宿主机与其他业务共用，延迟结果也不用于 10% 门禁。

## D2 私有清单

[预检工具](../../lab/w12.py) · [离线校验器](../../lab/w12_check.py) · [测试](../../lab/w12_test.py)

以下 D2 命令仅用于已分配的专用实验机。工具不执行 SSH、磁盘初始化、建桶、进程控制或故障注入。部署和清理由操作人员另行获准并执行。清单字段仅记录已有授权，填写字段无法授予操作权限。私有文件放在实验卷之外，不填写凭据。每轮使用新目录和运行编号。

```bash
set -euo pipefail
umask 077
mkdir -p dist
cycle=$(mktemp -d "$PWD/dist/w12-private.XXXXXXXX")
python3 -B lab/w12.py template >"$cycle/inventory.json"
```

1. 对照获准的主机清单，确认四台独立的专用 Linux 主机 A–D 和一台独立的 x86_64 Linux 客户端 E，五台均符合同一种 `placement`。物理资产映射单独保密。虚拟化检测和编号各异都不足以单独证明物理隔离。审核后将 `environment` 设为 `isolated-lab`。分别记录预检、部署、清理和注入故障的授权，未单独获准时保持故障权限为假。
2. `asset` 填唯一资产代号，核实归属后才能将 `dedicated` 设为真。`machine_sha256` 填本机 `sha256sum /etc/machine-id` 第一列。填写绝对挂载根路径和 `findmnt -nro UUID --mountpoint "$mount"` 所得的小写文件系统 UUID。每台主机使用独立的本地可读写空文件系统，至少剩余 2 GiB，E 也需独立暂存卷。发现其他文件即停止，不得为通过检查而删除原有数据。
   - `vm` 方式下，`hypervisor` 填宿主机的私有代号，五台必须各不相同。确认已关闭该虚拟机的在线迁移、自动故障转移和计划迁移后，才能将 `pinned` 设为真。确认虚拟磁盘位于该宿主机的本地存储，而非 NFS、SAN 或复制存储池后，才能将 `local_storage` 设为真。克隆的虚拟机须重新生成 machine-id 和文件系统 UUID。
   - `physical` 方式下，`hypervisor` 留空，两个标志保持为假。
3. 每台主机填写已获准且现有的 TLS 监听地址 `tls_dns` 与 `tls_port`，将 PEM 格式实验 CA 证书包的 SHA-256 填入 `ca_sha256`。每台主机仅与清单中其余四个对端完成 TLS 握手，不发送 S3 请求。5 秒预算包含 DNS、连接和握手。此项仅验证指定监听端的信任与连通性，部署时另查实际 S3 和节点间 TLS。
4. 将同一获准清单和 CA 通过实验环境私密渠道分发。逐机按本机角色运行探针。systemd-detect-virt 在 `physical` 下须返回 none，在 `vm` 下须返回 kvm 或 vmware，容器和软件模拟均被拒绝。另需 findmnt 和已同步的 chrony，[系统时钟修正量](https://chrony-project.org/doc/4.7/chronyc.html)不得超过 100 毫秒。E 需使用有权访问 /dev/fuse 和 fusermount3 的非 root 用户。时间及空间阈值是本实验拟定的准入值。探针记录内核、架构、CPU 数、可用空间和对端握手耗时。将五份私有快照汇集到本轮目录。

```bash
# 在每台主机设定已获准的本地 cycle、role（A 至 E）和 ca。
python3 -B lab/w12.py probe "$cycle/inventory.json" "$role" "$ca" >"$cycle/$role.json"
# 收齐五份快照后在协调端运行。
python3 -B lab/w12.py plan "$cycle/inventory.json" "$cycle" >"$cycle/plan.json"
python3 -B lab/w12_check.py blank "$cycle/inventory.json" >"$cycle/outcome.json"
```

## 部署与清理核对

生成计划须有部署与清理两项授权，五份快照均需匹配清单且不超过 30 分钟。改变清单后须重新采集。每次操作前重新核实归属。生成空白记录后，单独保存私有原始证据。

1. 再次确认空卷，使用固定摘要的 RustFS 镜像，每个存储节点一卷。核验 TLS，通过管理状态确认同一集群、四个在线节点、一个四盘集合和校验分片数 2。记录每个节点实际的卷 UUID、镜像与部署位置，将 `sets` 填为 `[4]`。不从校验分片数推断写仲裁，实际仲裁测试留在另行授权的 W14 故障范围。
2. 使用本轮运行编号作为临时桶名和资源标签。新建仅限本桶的身份，分开管理、标记写入和独立读回权限。保留签名 Host 并禁用代理重试。在 E 验证四条直连路径和轮转代理。经 A、B、C、D 和代理各写一个不同标记，填写每个标记的预期 SHA-256、经五条路径首次完整读回的摘要及实际后端。代理须覆盖至少两个后端。正文、TLS 详情和访问日志均不公开。
3. 结果不明时停止。清点草稿，清理前先导出并核验异常数据。依次卸载、中止本轮未完成的分块、移除本轮对象与桶、撤销临时身份、停止本轮进程并核查残留。禁止自动擦盘。独立核实后才能填写零。重新读取虚拟机与宿主机的对应关系并填入 `placement_after`，`physical` 方式下每个角色填空字符串。对应关系改变或未复查时，本轮无效。记录完成时间，单位为 UTC Unix 秒。重新独立确认空卷后，换新编号在相同获准资产上重复一轮。
4. 在协调端运行下列命令，核对已有记录、时间顺序及清单绑定。离线校验器无法证明人工观测的真实性，也不能直接放行 W13。仅可在复核后公开限定字段的摘要。

```bash
python3 -B lab/w12_check.py d2 "$first_cycle" "$second_cycle"
```
