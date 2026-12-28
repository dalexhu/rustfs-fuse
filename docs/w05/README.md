# v0.2.0-alpha.1 · 读写验收与升级指南

这是 Linux 单节点实验版的候选说明。v0.1.0 仍是稳定只读版。准备测试时先使用可丢弃的独立桶，保持单挂载、单写者。写入、覆盖、删除都会作用于真实对象。不要使用生产桶，也不要让其他应用同时修改对象。

## 部署边界

| 组合 | 适用范围 |
| --- | --- |
| RustFS 1.1.0 单节点，未启用版本控制，普通对象 | 读写实验目标，保持一个键对应一个文件 |
| Linux ARM64 / OrbStack，FUSE 3 | 从源码构建，在真实内核上执行编辑器、故障与性能测试 |
| Debian 13 amd64，glibc，Linux x86_64 GNU 压缩包 | 候选包在 ARM64 内核上用模拟用户空间复验，原生 x86_64 FUSE 尚待验证 |
| 启用或暂停版本控制，或者无法查询版本状态 | 拒绝实验读写挂载，可单独尝试只读模式 |
| 其他 RustFS 版本、分布式部署、其他 S3 服务 | 未验收，保持只读。客户端不会识别服务端品牌或自动验证集群拓扑 |
| macOS、Windows、可写 mmap、数据库、多主机并发写 | 不支持 |

只使用普通二进制对象。检测到自定义元数据、标签、非默认内容类型、语言、编码、下载方式、过期时间或缓存属性时，实验模式拒绝打开、覆盖、删除及替换。带加密、锁定或特殊存储属性的对象也不在支持范围。未保证保留 ACL、所有服务端扩展属性或纯元数据并发变化。对象检查和提交之间仍可能发生竞态。权限和时间调整仅在本次挂载可见。

## 升级和回退

1. 保留 v0.1.0 二进制、配置和 SHA256SUMS。停止写入并验证独立备份。关闭句柄，卸载原挂载。准备空挂载点和位于挂载外、使用持久化本地文件系统的私有工作目录。不要重复使用旧的暂存路径。
2. 在可信来源获取候选包和校验文件，独立目录内运行以下命令。核对 BUILDINFO 和版本。正式发布包应含 commit 字段，tree 字段表示本地试包。不要覆盖稳定版程序。

```sh
set -eu
sha256sum -c SHA256SUMS
name=rustfs-fuse-v0.2.0-alpha.1-linux-x86_64
tar -xzf "$name.tar.gz"
cat "$name/BUILDINFO"
bin="$PWD/$name/rustfs-fuse"
"$bin" --version
```

3. 先用只读凭据和 `--read-only` 检查对象、卸载，再换独立测试桶写凭据。桶级权限为 ListBucket 和 GetBucketVersioning，对象级权限为 GetObject、GetObjectTagging、PutObject 和 DeleteObject。通过 SDK 凭据链提供，不在命令行传密钥。以下变量分别为测试桶名、空挂载点、受信 HTTPS 地址和全新暂存目录。仅本机 HTTP 环回测试需要另加 `--allow-http`。

```sh
"$bin" mount "$TEST_BUCKET" "$MOUNT" --endpoint "$ENDPOINT" \
  --experimental-read-write --staging-dir "$STAGE" --staging-mib 256
```

4. 前台运行，在另一终端试写后用独立 S3 GET 比较内容，再卸载重挂。一个文件最多一个写句柄。先用小文件，单文件限制 64 MiB，暂存总逻辑容量默认 256 MiB，目录树最多 16,384 个节点，打开句柄上限 4,096。回调串行，挂载时固定路径及 ETag，外部新增对象需重挂。只支持已有目录内同目录文件改名。跨键替换不原子，备份和交换文件可能短暂出现在桶中。
5. 回退时关闭编辑器，停止其他访问，退出挂载目录并执行 `fusermount3 -u "$MOUNT"`。确认进程退出且挂载点消失。若有未提交内容或退出异常，保留暂存目录，用本版的 [recover 命令](../w04/README.md) 导出并核对。移除写权限，切回 v0.1.0 和只读凭据，重新用 `--read-only` 挂载并对比校验和。回退程序不会撤销已经写入或删除的对象，需要从独立备份恢复历史内容。

## 验收矩阵

- [编辑器复验](../w02-w03/README.md)涵盖 Vim 两种备份策略、sed -i、cp、随机改写和重挂。另测 Vim 9.1 在挂载目录创建交换文件并执行 preserve，保存退出清理成功。向受保护对象强制保存时，Vim Ex 模式输出错误并非零退出，原内容保持不变。未验证图形界面提示、VS Code、JetBrains 或其他编辑器。
- 用具有写权限的身份运行只读挂载，代理只观察到 HEAD 和 GET。缺失模式、读写参数不全和冲突参数在接触网络前失败。另以只读凭据运行拒写回归。8 类特殊对象均检查内容和原属性。打开后再加标签，fsync 和关闭报错，保留本地草稿。
- [W04 恢复](../w04/README.md)独立验证异常退出、结果未知、断连、权限撤销、磁盘耗尽和外部修改。失败后应保留日志，不盲目重试。

## 性能

[60 次原始记录](raw.jsonl) · [统计表](summary.md)

2026-12-28，Linux ARM64 OrbStack，Rust 1.98.1 release，RustFS 1.1.0 单节点和 Nginx 回环代理。每个大小新挂载一次，20 次打开已有对象、按偏移改 1 字节、fsync 和关闭。每次用独立 S3 客户端逐字节回读，验证请求不计入代理流量。每组 p95 取排序第 19 个样本。除峰值和 p95 外报告中位数。下载为 206 响应体，上传为 PUT Content-Length，HTTP 合计为代理请求和响应字节，包含头部和元数据，不含 TCP 开销。每 2 ms 采样暂存目录文件占用块，可能漏掉瞬时峰值。RSS 取挂载进程 VmHWM。

64 MiB 对象即使只改 1 字节也会下载和上传各 64 MiB。该组 fsync p95 约 269 ms。适合小文件低频保存。不能外推到外部网络、原生 x86_64 或高并发写入。

## 复现

按 W02/W03 的说明构建 lab 镜像。使用当前 Linux 架构的 release 二进制，Python 3.11+，可信开发机和独立 Docker 引擎。运行以下命令会创建临时 RustFS 和测试账号，结束后清理。

```sh
cargo build --release --locked --bin rustfs-fuse
export RFF_BIN_DIR="$PWD/target/release"
bash lab/s3.sh w05
bash lab/s3.sh w05 bench >w05.log
grep '^{' w05.log >w05.jsonl
python3 lab/summarize_w05.py w05.jsonl
bash lab/s3.sh rust-editor
bash lab/s3.sh recovery
```

发布前从已锁定的干净提交执行 `bash lab/package.sh "$commit"`，然后执行 `bash lab/s3.sh candidate "$PWD/dist/v0.2.0-alpha.1" "$commit" "$stable"`。stable 指向含 v0.1.0 原始压缩包的目录。候选复验脚本先检查固定的稳定版摘要，再测试新旧客户端读写切换。发布时保留 v0.1.0 的 Latest 状态，alpha 仅标记为预发布。
