# W09 · 原生 FUSE 单机及集群保存验证

[English](README.md) · [规划](../v0.2.0-alpha.2.zh-CN.md) · [S3 前置检查](../w08/README.zh-CN.md) · [原生运行记录](https://github.com/dalexhu/rustfs-fuse/actions/runs/52390309651) · [Linux CI](https://github.com/dalexhu/rustfs-fuse/actions/runs/52390310854)

## 范围与结果

2026-12-28（UTC），[测试工作流](../../.github/workflows/native.yml)在 RustFS 1.1.0 上验证已发布的 Linux x86_64 alpha.1 二进制，用已发布的 v0.1.0 回退。两个压缩包均需符合固定 SHA-256。GitHub 托管原生 Linux x86_64 虚拟机上，Debian 13 容器内的普通用户执行挂载。每组重新创建空桶、账号、网络和存储。

| 组别 | 挂载路径 | 含清理的通过记录数 |
| --- | --- | ---: |
| [N1](N1.log) | 单机环回地址 | 35 |
| [D1 直连](A.log) | 固定转发至 A，从 B 外部写入，在 D 重挂 | 36 |
| [D1 代理](proxy.log) | 同一代理轮流转发至各节点，在 D 重挂 | 36 |

D1 在同一主机上运行四个进程，16 个易失 tmpfs 盘组成一个纠删码集合。字节比对直接访问四个入口，测试 SDK 关闭重试。每条路径有独立运行 ID。通过记录数包含准备、卸载和资源清理，不能直接当作独立用例数。

- **挂载策略。** 省略模式或参数冲突时，在发出请求前拒绝启动。显式只读即使有写权限也拒绝修改。审计代理确认只读检查期间零变更请求。缺少 GetBucketVersioning 权限、启用版本控制和暂停版本控制三种情况下均拒绝读写挂载。
- **编辑器。** Vim 的 backupcopy 两种模式、交换文件保存与清理、保留旧句柄时 sed -i、cp、截断、稀疏写、空文件和删除通过。覆盖元数据、打开后追加标签、第二写者，以及 Vim 保存到受保护目标时的可见错误。
- **内容。** 固定种子 42，执行 128 次 pwrite。四个 fsync 检查点分别将挂载内容及远端字节与独立的 65,536 字节参考缓冲区比对。末字节为感叹号的 64 MiB 稀疏文件重挂后完整。越界写返回 EFBIG，原内容不变。另用 3 MiB 暂存配额验证不会提交部分编辑。边界测试两次挂载均使用 128 MiB 暂存配额。
- **替换。** [观测脚本](../../lab/rename_probe.py)在转发源键 DELETE 前读取两个键。替换前两键内容不同，观测时均为新内容，成功后只剩目标键，证明跨键改名不是原子操作。观测会延长重叠时间，不能据此估计正常持续时间。
- **冲突。** 外部覆盖和删除导致 ESTALE，外部版本保留或对象保持删除。此时带暂存草稿非零退出符合预期。离线导出恢复了本地字节，包括外部已删除对象的本地编辑。
- **回退。** 撤销写权限后 PUT 返回 403。v0.1.0 可读未修改的基线及已保存对象，拒绝新写入。各组检查挂载残留并清理本轮 Docker 资源。

范围仍限无版本控制的临时桶、单挂载单写者。第二个 S3 客户端仅用于注入冲突。未验证独立多机 D2、失去仲裁、节点重启或数据持久性。后续 W10 负责故障及性能验证。

## 复跑

使用符合 [W06](../w06/README.zh-CN.md) 和 [W07](../w07/README.zh-CN.md) 前置条件的隔离原生 x86_64 运行器。测试容器使用 /dev/fuse、SYS_ADMIN 并解除容器的 AppArmor 限制。在包含本次改动的受信版本手动运行 Native validation，或使用干净检出和全新的 dist/packages 目录执行下列命令。

```bash
set -euo pipefail
docker build --platform linux/amd64 -t local/rff-w89:dev - < lab/Dockerfile.validation
for tag in v0.2.0-alpha.1 v0.1.0; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
bash lab/validate_writes.sh
```

脚本在新建的 dist/write-tests.* 目录保存证据，W08 通过后才执行挂载组。离线复核原生日志摘录可执行 `python3 lab/check_w09.py docs/w09`。[运行环境和前置检查](native.txt)与[本地模拟检查](local.txt)分开记录。
