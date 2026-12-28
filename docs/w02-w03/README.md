# W02 / W03 · Linux Rust 读写原型

2026-12-28 在 b204be6 基础上开发。实验模式使用正式 Rust 二进制、fuser 和 AWS Rust SDK。Python 只负责准备数据、运行编辑器和通过独立 S3 客户端校验。已发布的 v0.1.0 保持只读。

## 使用边界

只用于可丢弃的单节点 RustFS 测试桶。会真的上传、覆盖和删除对象。使用单一挂载和独占写权限，不允许其他应用同时写入同一命名空间。只支持已有目录下的普通文件。需要 ListBucket、GetObject、GetObjectTagging、PutObject 和 DeleteObject，实验账号只授予测试桶权限。

- 命令须同时给出 `--experimental-read-write` 与 `--staging-dir`，与其他模式互斥。后者必须是可信本地父目录下的新路径，位于挂载点外。目录 0700，数据文件 0600。正常卸载清理干净的暂存数据。
- 挂载时分页列举，固定路径和 ETag，最多 16,384 个节点（含目录）、128 页、4,096 个打开的句柄。缺少强 ETag、非法路径或者文件与目录同名时拒绝加载。外部新增对象需重挂才可见。相同 ETag 的变化、纯元数据变更和并发创建前缀仍可能无法检测。
- 单文件 64 MiB，全部已暂存文件按逻辑大小计费，默认 256 MiB，可用 `--staging-mib` 设置 1–4096。打开时按条件 Range GET 下载整个文件，即使是只读打开。写回时将整个文件读入内存并条件 PUT。回调串行执行，慢请求会阻塞其他操作。
- 只使用无标签、无自定义元数据、无版本控制的普通二进制对象。检测到部分特殊属性会拒绝操作，包括自定义元数据、对象标签和非 application/octet-stream 类型。不能保证保留 ACL、其他对象属性、权限和时间戳。模式与时间调整仅在本次挂载内有效。
- 暂不支持跨目录改名、目录树修改、同时打开两个写句柄或写句柄未关闭时的改名替换。未验证桌面 IDE、交换文件、分布式部署、可写 mmap 或数据库。Vim 的先备份再创建流程可能使原路径短暂缺失。

## 提交与失败语义

[W02 暂存和句柄](../../src/writeback/mod.rs)按 inode 管理暂存。启用 FUSE_ATOMIC_O_TRUNC，在执行截断前先排除第二个写者。同一 inode 内能读到本地修改，替换后旧读句柄继续引用原文件。[W03 回调](../../src/writeback/fuse.rs)在 fsync 及可写句柄 flush 时提交，成功后更新基线并清除脏标记。dup 关闭也可能触发 flush。release 只清理，不承担远端持久化。

[传输层](../../src/s3.rs)对新建使用 If-None-Match 星号，对覆盖和删除使用已知 ETag 的 If-Match。保存时不把外部的新 ETag 当成编辑基线。同目录替换先条件提交目标，再条件删除源。外部可能看到两个键，跨键不具备原子性。如果目标成功后源清理失败，检查桶内两份对象，禁止盲目重放。

发生冲突返回 ESTALE。已经有未提交数据时发生写入或配额错误，会阻止后续关闭提交不完整文件。正常卸载时若仍有脏文件，程序非零退出，保留 `<inode>.data` 和尽力写出的同编号 `.key`（原始 UTF-8 对象键，不可直接拼成本地路径）。先把数据复制到安全位置，再手工比对远端版本。没有崩溃恢复日志，强制退出可能没有键名映射，超时后提交结果也可能不明。这些属于 W04。

## 复验

按[项目说明](../../README.md)准备 Docker、mc、curl、OpenSSL、具备 /dev/fuse 的 Linux 环境和 local/rff-m1:dev。仓库根目录执行下列命令。镜像须与测试机 Linux 架构一致。

```sh
set -eu
out=$(mktemp -d)
docker build -t local/rff-editor:dev -f lab/Dockerfile.editor lab
docker run --rm -v "$PWD:/src:ro" -v "$out:/out" local/rff-m1:dev sh -ec '
  mkdir /tmp/build && cd /tmp/build
  cp -R /src/Cargo.* /src/rust-toolchain.toml /src/src /src/tests /src/examples .
  cargo fmt --all -- --check
  cargo clippy --locked --all-targets -- -D warnings
  cargo test --locked --all-targets
  cargo build --locked --all-targets
  cp target/debug/rustfs-fuse target/debug/examples/sdk_probe /out/
'
RFF_BIN_DIR="$out" bash lab/s3.sh rust-editor
```

[实测输出](editor.txt) · [测试脚本](../../lab/rust_editor.py) · [总体计划](../v0.2.0.zh-CN.md)

环境为 Linux 7.3.7-orbstack aarch64、fusermount3 3.17.2、Rust 1.98.1、RustFS 1.1.0 单节点、普通用户挂载。实验使用带固定摘要的服务端镜像、一次性桶和独立账号。

| 项目 | 实测 |
| --- | --- |
| 构建与静态检查 | fmt、Clippy 拒绝警告、全目标构建通过。独立于 P04 的版本 36 个 Rust 测试通过，含本地 P04 的版本 40 个通过 |
| 编辑器 | Vim 关闭交换文件，显式启用两种 backupcopy。两次保存后检查目标和备份清理。sed -i 成功，替换前的打开句柄仍可读旧内容 |
| 随机修改 | 128 次固定种子偏移写入，每 32 次与内存模型和 S3 GET 做全字节比对。另测越过 EOF 零填充、跨 1 MiB 边界、截断、空文件、cp、重挂 |
| 同步 | 两次 fsync 和关闭重复描述符仅一次 SDK PUT 调用，再写再同步累计两次。已检查远端内容 |
| 错误路径 | 第二个带截断写者被拒，带元数据对象未被改写。测试文件上限、总配额、暂存部分写失败、新建竞争、外部覆盖、删除和改名冲突。卸载后逐份检查 3 组暂存数据和键名 |
| 只读回归 | 独立版本通过 fuse、sdk、directory、metadata、coalesce、read、faults。只读挂载拒绝 11 次修改尝试，清单未变。含 P04 的工作区另测 reuse、read、faults |

此阶段只验证原型。实验版仍需 [W04 和 W05](../v0.2.0.zh-CN.md) 的故障恢复与发布验收。
