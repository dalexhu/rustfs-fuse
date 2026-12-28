# W04 · 中断恢复与写入错误

基于 [W02/W03](../w02-w03/README.md) 的 Linux 实验模式。恢复提供离线导出、在线只读核对和人工选择副本。恢复命令不向桶发起 PUT 或 DELETE，也不会清空暂存目录。示例仅用于独立测试桶。

## 遇到异常退出时

1. 停止写入，确认原挂载进程已退出。必要时卸载残留的 FUSE 挂载。保留原暂存目录，避免把它放在会随进程或主机重启清空的位置。活动进程持有目录排他锁。
2. 用运行挂载的同一用户导出。源目录必须是私有目录，输出路径不能已存在或位于源目录内。离线导出不需要凭据。示例中的 STAGE 为原暂存路径。选择有充足空间的持久化本地路径保存导出副本。

```sh
case_dir=$(mktemp -d "$HOME/rff-recovery.XXXXXXXX")
rustfs-fuse recover --staging-dir "$STAGE" --export-dir "$case_dir/offline"
```

3. 核实 endpoint 和桶后可另做一次在线检查。指定与挂载相同的 region，默认 us-east-1。本地 HTTP 环回实验才使用 --allow-http。此步骤不从日志自动选择网络地址，使用 SDK 凭据链。建议只给 ListBucket 和 GetObject 权限。

```sh
rustfs-fuse recover --staging-dir "$STAGE" --export-dir "$case_dir/checked" \
  --endpoint "$RUSTFS_ENDPOINT" --bucket "$TEST_BUCKET"
```

4. 每个数字 ID 对应一组文件。`.json` 记录原键和版本，`.data` 是本地内容，`.status` 是核对结果和导出 SHA-256。键名只作为元数据，不能作为本地路径执行。按 ID 查看并验证内容，尤其注意未同步的修改可能只有部分数据。错误退出时仍应保留已导出的文件和原目录。不要把无记录的缓存文件当成已提交版本。旧版只留下的 .key / .data 需要手工比对。
5. 使用全新的暂存目录重挂测试桶。确认选择的副本完整后，使用独占新建方式恢复到另一个名字。下例仅在明确决定写入测试桶时执行，SOURCE 是选中的 .data 路径，DEST 是挂载点内未使用的新文件名。禁止自动覆盖原键。重新挂载并通过独立 S3 GET 验证后再决定如何处理原目录。

```sh
python3 - "$SOURCE" "$DEST" <<'PY'
import os, shutil, sys
with open(sys.argv[1], "rb") as src, open(sys.argv[2], "xb") as dst:
    shutil.copyfileobj(src, dst)
    dst.flush()
    os.fsync(dst.fileno())
PY
```

## 如何判断状态

| 日志 phase | 含义 |
| --- | --- |
| editing | 已记录本次编辑，尚未记录发出上传。数据可能不完整 |
| sending / deleting | 已同步提交意图。服务端可能没收到、已完成或仍在处理 |
| conflict / rejected | 发现基线变化、前缀冲突、权限或本地资源错误。查看 errno 和远端现值 |
| confirmed | 已收到 PUT 确认，记录可能尚未移除 |
| cleanup | 改名目标已确认。需分别核对目标和原键，不能直接删除原键 |

在线核对中，target 为 confirmed_match 表示已确认的 ETag 和逐字节检查均匹配。bytes_match 只说明当前内容一致，相同内容可能产生相同 ETag，不能证明哪个请求成功。base_present 表示基线 ETag 和长度仍匹配。different、absent 分别表示不同和未找到。改名的 source 单独检查原键的 ETag。offline 表示没有请求 S3，unverified 表示无法确认，damaged 表示本地内容与提交前保存的 SHA-256 不一致。命令退出 0 表示完成核对，不代表没有冲突。

## 实现与约束

[日志实现](../../src/writeback/journal.rs)在首次修改前写入身份和基线。提交前同步本地数据并记录摘要，临时记录经文件同步、同目录改名和目录同步后才允许发送请求。目标成功后先记录确认，再按源 ETag 有条件清理。目标已经提交而源清理失败时返回 EIO 并保留 cleanup 记录，避免 Linux 对 ESTALE 的重试掩盖部分成功。独立删除先暂存原内容，因而也受单文件大小和暂存配额限制。

这是进程崩溃恢复实验。未同步数据不承诺断电持久化，目录锁依赖本地文件系统，在线核对不是跨键一致快照。权限、版本桶、对象元数据、同内容替换和跨键原子性仍受 [W02/W03 限制](../w02-w03/README.md)。未验证多节点或多写者生产使用。

## 复验

按 [W02/W03 构建步骤](../w02-w03/README.md) 从当前源码创建 Linux 二进制和实验镜像，在仓库根目录沿用 out 运行。测试脚本创建一次性 RustFS 实例和测试账号，在容器内启动代理、使用 2 MiB tmpfs，并只对该账号临时撤销和恢复测试策略。

```sh
export RFF_BIN_DIR="$out"
for stage in recovery rust-editor read faults; do
  bash lab/s3.sh "$stage" || exit 1
done
```

[故障注入脚本](../../lab/recovery.py) · [实测结果](recovery.txt)

## 2026-12-28 验证记录

基线为 [02538c3](https://github.com/dalexhu/rustfs-fuse/commit/02538c371c575000d1baafcd72e130f2ecb85be4)。环境为 Linux ARM64 / OrbStack、Rust 1.98.1、FUSE 3.17.2、单节点 RustFS 1.1.0，测试进程使用普通用户。隔离版本与含本地 P04 的工作区各通过一次完整的 17 项恢复测试，PASS 行逐项一致。两者分别通过 38 和 42 个 Rust 测试、格式检查、Clippy 拒绝警告和锁定依赖构建。

- 使用 SIGKILL 在本地编辑后、代理转发 PUT 前、服务端处理后响应到达前、fsync 确认后以及源删除前后中断。验证重新挂载、独占新建恢复、确认过的远端数据和导出副本。
- 代理主动断连，或在 PUT 成功后延迟响应 12 秒，超过客户端 10 秒超时。前者远端仍为原版，后者远端与导出内容一致。另测相同字节且实际未转发 PUT，验证不会把内容一致当作提交成功证明。
- 实际撤销并重新附加测试策略，模拟并发覆盖、上传时基线变化、文件转同名前缀。清理阶段外部修改源对象时，已验证返回 EIO，目标副本和外部新版本都保留。普通删除成功后丢失响应时仍能导出原内容。
- 实际填满 2 MiB tmpfs，检查写入与关闭均报告 ENOSPC、原对象不变、部分草稿可导出。校验活动目录锁、桶不匹配、禁止覆盖现有导出、摘要不匹配，以及恢复期间没有远端修改请求。
- 实测输出省略随机容器名。故障场景刻意保留文件并检查客户端非零退出，所以日志中的 staged files remain 和 read-write session failed 为预期结果。测试脚本会校验最终状态和返回码。
- 含 P04 的工作区另外通过 rust-editor、read 和 faults 回归。128 次随机改写、Vim、sed、重挂回读正常，只读模式拒绝 11 次写入且清单未变。
