# 实验读写回归验证 · 2026-12-29 UTC

[English](write-regression.en.md) · [FUSE 回归脚本](../lab/write_regression.py)

这些修复在原生性能构建之后完成，仅保留于本地，尚未发布。Linux ARM64 容器通过真实 FUSE 挂载访问隔离的 RustFS 单节点临时桶。测试容器和客户端均为 ARM64。两个参考归档只校验摘要。修复前使用 71c26d6 默认构建，两个断言独立执行，避免遍历失败跳过超时验证。

| 检查 | 修复前 | 修复后 |
|---|---|---|
| 遍历子目录时逐个删除 600 个对象 | 删除 340 个，剩余 260 个 | 删除 600 个，S3 列表为空 |
| 上行限速每秒 5,000,000 字节，覆盖写入 64 MiB | 10.42 秒报 ETIMEDOUT，保留草稿 | fsync 用时 15.02 秒，远端逐字节一致 |
| 同时存在文件与其子键 | 通用错误 | 拒绝挂载并指出冲突键 |

目录游标的 1、2 留给点目录，其余条目使用单调分配的 inode 编号加二。删除之前返回的文件不会改变游标。目录按 inode 顺序实时枚举，遍历期间可能看到新建文件。只读模式的快照行为保持不变。

仅调整整对象条件 PUT 的超时。基础 10 秒，每开始 1 MiB 增加 1 秒，64 MiB 上限对应 74 秒。慢请求可能让其他操作等待更久。结果未知时保留暂存目录，不自动重试。编辑器和恢复实验均通过，覆盖响应丢失、小对象响应延迟、冲突和配额耗尽。

删除操作先暂存原对象，再执行条件删除。超过 64 MiB 可能返回 EFBIG，暂存空间不足可能返回 ENOSPC。读写挂载诊断会引用不合法或冲突的键名，分享日志之前请脱敏。

候选包验收现已用包内程序执行两轮上述检查，见[验收步骤](w11/README.zh-CN.md)。

## 在隔离 Linux x86_64 主机复测

需要可用的 /dev/fuse、Docker、Rust、mc、gh 和尚不存在的 dist/w16/N1-regression 输出目录。脚本沿用 W16 包布局。ARM64 验证改用本地 ARM64 测试镜像，跳过执行 x86_64 参考程序。

```bash
set -e
mkdir -p dist/packages
for tag in v0.1.0 v0.2.0-alpha.2; do
  gh release download "$tag" -R dalexhu/rustfs-fuse -p '*.tar.gz' -D dist/packages
done
docker build --platform linux/amd64 -t local/rff-w89:dev - <lab/Dockerfile.validation
cargo build --locked --bin rustfs-fuse
cp target/debug/rustfs-fuse dist/packages/w16
export W16_DIGEST=$(sha256sum dist/packages/w16 | cut -d' ' -f1)
bash lab/w16.sh N1 regression smoke
```
