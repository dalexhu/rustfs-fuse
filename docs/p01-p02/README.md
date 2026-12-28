# v0.1.1 P01–P02 · 元数据请求归因与正确性回归

2026-12-28，基于 v0.1.0 的读路径和零 TTL 加入实验事件。沿用 [M5 实验环境](../m5.zh-CN.md)，RustFS 1.1.0、Linux ARM64、FUSE 3 和独立临时桶。调试构建仅用于计数和正确性，吞吐对照仍以 [T20](../t20/README.md) 为准。

## 复现

仅在可信开发机使用支持 /dev/fuse 和 SYS_ADMIN 的本地 Docker。宿主需 Bash、mc、OpenSSL、curl。以下命令分别运行离线回归、独立实验和包含该实验的全套验证。

```sh
cargo test --locked --test directory --test file
docker build -t local/rff-m1:dev lab
bash lab/s3.sh metadata
bash lab/verify.sh "/tmp/rff-check-$(date +%s)"
```

[实验脚本](../../lab/metadata.py) 仅给挂载进程设置 `RUSTFS_FUSE_LAB_TRACE=1`。事件只有固定操作名，默认关闭。测试进程按阶段读取标准错误和 [代理日志](../../lab/read.conf)，跳过启动预检，串行执行，每段结束等待 100 ms 再核对。计数不含键名、请求头内容或凭据。回调数受内核和目录缓冲区影响，异步 release 可能跨阶段。此方法不用于按并发请求追踪延迟。

## P01 请求分解

[原始计数](baseline.jsonl) 中，store 是客户端发起的调用，proxy 是代理观测到的 HTTP 请求，缺省项为零。各阶段两者逐项相符。

| 阶段 | 样本 | LIST | HEAD | GET |
| --- | ---: | ---: | ---: | ---: |
| 仅列名并核对 10,001 个名字 | 1 | 12 | 0 | 0 |
| 不同文件的路径 stat | 32 | 64 | 64 | 0 |
| 首次以只读方式打开另一文件 | 1 | 2 | 3 | 0 |
| 对该描述符 fstat | 1 | 0 | 1 | 0 |
| 读 32 字节 | 1 | 0 | 0 | 1 |

目录路径探测用 1 次 LIST，按每页最多 1,000 项读取快照再用 11 次。路径 stat 经过根下目录和子项两次 lookup，各用一次 LIST 判断目录优先。子项无后代，lookup 再 HEAD 确认文件。目录 getattr 使用本地属性，文件 getattr 再 HEAD 刷新。首次 open 额外的 HEAD 用于绑定长度和强 ETag，后续 fstat 单独刷新属性。参见 [路径查找](../../src/namespace.rs)、[挂载回调](../../src/mount.rs) 和 [文件版本](../../src/file.rs)。

这解释了 T20 每项 4 个请求。串行调用缺少重叠，P03 合并在途请求的收益需另测并发访问同一键，不能据此推断单线程能达到每项 3 个请求。当前不改变 TTL，也不跳过打开时的版本检查。

## P02 回归边界

- 独立写入端在枚举后覆盖对象。旧描述符读返回 ESTALE，新路径属性及重开内容更新。删除后已打开描述符返回 ESTALE，路径 stat 与重开返回 ENOENT。
- 恢复文件数，创建与已有文件同名的前缀。写入端直接检查文件位于第一页末尾，前缀位于第二页。重新枚举无漏项或重复，路径切换为目录且子文件可读。原对象未改变，旧描述符仍能读它。
- 挂载端保留列桶权限，单独撤销 GetObject。列名成功，stat、open 和已有描述符的 pread 均返回 EACCES。恢复权限后重开成功。代理检查条件 Range、412、404、HEAD/GET 403 及无写请求。
- [目录测试](../../tests/directory.rs) 在第二页等待期间丢弃 future。用同一预算重新从首页获取，检查两种跨页顺序和续页标记。[文件测试](../../tests/file.rs) 在打开时取消 HEAD，使用同一单槽句柄表验证拒绝与恢复。此处取消由 Tokio 超时模拟，未对内核 FUSE_INTERRUPT 作保证。

## 验收结果

本轮格式检查、Clippy、28 项 Rust 测试通过。完整入口的 fuse、sdk、directory、metadata、read、faults 六阶段全部成功，包含七类故障和 20 轮挂卸。末轮在途卸载清理后文件句柄、目录句柄和任务数均为零。以上是本地 Linux ARM64 结果。
