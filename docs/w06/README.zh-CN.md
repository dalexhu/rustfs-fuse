# W06 · 原生 Linux x86_64 发布包基线

[English](README.md) · [规划](../v0.2.0-alpha.2.zh-CN.md) · [首次通过的运行记录](https://github.com/dalexhu/rustfs-fuse/actions/runs/52387225197)

2026-12-28，GitHub 托管 Ubuntu 24.04 x64 虚拟机使用已发布的 alpha.1 包，通过 15 项单机检查和 1 项离线恢复检查。宿主机报告 AMD EPYC 9V74、Microsoft 虚拟化、Linux 7.0.0-1020-azure，本地 x86_64 Docker daemon 与宿主机共享内核。Debian 13 直接执行 amd64 程序。[原发布复验](../v0.2.0-alpha.1-release.zh-CN.md)使用了模拟环境。

工作流核对标签指向 `5ba84ba868f425be229eef573f8341048e3e5c41`、归档 SHA-256、BUILDINFO、ELF、两个发布包校验值和 RustFS amd64 镜像。[日志摘录](baseline.txt)保留平台摘要和真实挂载结果。普通用户覆盖 Vim 两种保存模式、sed -i、随机写与四次检查点、冲突、重挂和只读回退。另在禁网容器中以普通用户导出模拟的待确认草稿，逐字节比较通过。

## 复跑

工作流进入默认分支后，在受信版本上手动运行 [Native validation](../../.github/workflows/native.yml)。作业按需安装 FUSE 工具，校验固定摘要的 mc 包，用系统 ELF 加载器运行 mc，再通过只读 GitHub 令牌执行 `bash lab/native.sh`。可选参数为已发布的 alpha 标签及其完整提交号。宿主机检查会拒绝本机 ARM 模拟及远程 Docker 上下文。

最初两次尝试分别遇到 mc 包加载器路径缺失、Docker 默认 AppArmor 配置下挂载失败。脚本仅调整标签源码临时副本中 FUSE 测试容器的启动参数。该容器使用 /dev/fuse、SYS_ADMIN 并解除容器的 AppArmor 限制，只适用于受信的一次性运行器。发布二进制和宿主机配置保持原样。

临时分支通过推送触发并开启命令跟踪，保留的工作流仅手动触发且关闭跟踪。本次验证针对单节点 RustFS。集群环境见 [W07](../w07/README.zh-CN.md)。
