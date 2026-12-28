# W01 · 编辑器保存和条件写实验

2026-12-28 在 OrbStack Linux ARM64 的一次性单节点 RustFS 1.1.0 上执行。镜像摘要固定在 [s3.sh](../../lab/s3.sh)。每条命令新建临时容器、桶和限该桶的用户，退出时清理。只有两个独立写实验会给测试用户附加写权限。没有改变正式客户端或只读测试的权限。

## 复现

先按[项目说明](../../README.md)准备 lab 基础镜像、Docker、mc、OpenSSL、curl 和 Linux FUSE。在开发机仓库根目录执行。运行时不需提供任何已有桶或凭据。

```sh
set -eu
bash lab/s3.sh write-contract
docker build -f lab/Dockerfile.editor -t local/rff-editor:dev lab
docker run --rm -v "$PWD/lab:/lab:ro" local/rff-editor:dev bash /lab/editor_trace.sh
bash lab/s3.sh editor-mount
```

挂载实验需要容器访问 /dev/fuse 和 SYS_ADMIN，挂载进程使用普通用户。JSONL 保留每次成功运行的输出，省略随机容器名。脚本使用 Python 断言，不要设置 PYTHONOPTIMIZE。

## 观察

- [条件写记录](conditions.jsonl)来自 [write_contract.py](../../lab/write_contract.py)。普通 PUT、单分片的 CompleteMultipartUpload 均能用 If-None-Match 星号防止重复创建，并用旧 ETag 的 If-Match 拒绝覆盖。冲突返回 412，逐字节检查原内容。条件 DELETE 使用过期值返回 412，使用现值返回 204，之后 GET 为 404。
- P 表示 PUT，M 表示分片完成。PP、MM、PM 各测新建和替换，每种组合 10 次。两个线程在最后一次请求前同步，关闭 SDK 重试。60 次都只有一个 200，另一方为 409 或 412，GET 内容与胜者一致。样本不覆盖集群、版本桶、对象锁、多分片、大对象或进程崩溃。
- [本地暂存实验](../../lab/editor_probe.py)在普通临时文件上做 128 次随机改写、截短到 8192 字节、从偏移 9000 写入，再整体条件提交并比对所有字节。另测本地替换后的条件提交和冲突。此阶段没有挂载。
- [本地系统调用摘录](syscalls.txt)由 Vim 9.1 和 GNU sed 4.9 在普通 Linux 文件系统生成，已规整随机路径。Vim 禁用交换文件，明确启用备份并清空 backupskip。backupcopy=yes 复制备份再截短原文件，no 先移动原文件再创建。sed -i 写完关闭新文件后才 renameat。
- [真实挂载结果](mount.jsonl)来自独立的 [Python FUSE 实验](../../lab/editor_mount.py)。两种 Vim 模式和 sed -i 各自保存后，由独立进程用 S3 GET 核对内容。另测 pwrite、截断、零填充、重复 fsync、同步后再次修改。外部覆盖后，临时文件替换、原位写的 fsync 和 close 均返回 ESTALE，远端新内容和本地待处理数据经分别核对。

## 限制

实验只把 doc 映射到一个固定对象。所有其他名字均为临时本地文件，实验退出即销毁。只允许脚本中的单应用顺序操作。冲突后本地视图仍持有旧版本。先提交目标再本地替换存在中途失败窗口。没有日志恢复、目录同步、通用重命名、跨挂载一致性或元数据保留保证。不得用作日常挂载。Rust 实现和放行标准见 [v0.2.0 计划](../v0.2.0.zh-CN.md)。
