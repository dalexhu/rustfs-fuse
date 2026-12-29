# Alpha.2 发布评审

[English](README.md) · [S3 竞争](../w08/README.zh-CN.md) · [挂载](../w09/README.zh-CN.md) · [故障与成本](../w10/README.zh-CN.md)

仅覆盖 Linux x86_64。本版更新验证和打包流程，客户端写入语义与 alpha.1 一致。默认使用只读挂载。仅在 RustFS 1.1.0 未开启版本控制的临时桶上显式开启实验写入，每个普通对象最多 64 MiB、单写者。修改一个字节可能需要整对象下载及上传。跨键重命名不具备原子性。N1 为单节点，D1 为单机四进程，直连 A 或经代理访问。跨主机 D2 尚未验证。

升级前停止写入并保留私有暂存区。使用解压后的程序按[示例](../../README.md)挂载，检查 fsync 与关闭错误。失败时保留草稿并用对应版本的 recover 导出，再切回只读 v0.1.0，独立核对 S3 内容。回退不能撤销远端写入。

## 验收

在干净候选提交上以 candidate 模式运行 Native validation。构建一次，写入、故障、性能和缺陷回归四组并行作业共用同一包，每组用新资源连续执行两轮。性能只在同一作业内比较。Linux CI、所有原生作业及汇总检查必须通过。保留原包、SHA256SUMS 和源码提交，发布时禁止重新构建。

版本号只取自 `Cargo.toml`。准备新候选包前，先更新该文件和 `Cargo.lock`。版本已有标签时，工作流会拒绝构建。回归作业在 N1 上用包内程序执行[目录遍历删除和慢速上传检查](../write-regression.zh-CN.md)。已发布的 alpha.2 早于这项检查且无法通过，复核 alpha.2 时请使用其标签内的脚本。

从同一次运行下载全部产物，在对应检出目录中用独立记录的摘要核验。

```sh
gh run download "$RUN_ID" -D dist/review
python3 lab/check_w11.py dist/review "$(git rev-parse HEAD)" "$DIGEST"
```

发布后确认标签指向候选提交，在该版本标签上以 published 模式运行 native.yml，digest 传入评审时记录的 SHA256。下载到新目录再次核验并单独记录复验报告。稳定版保持 v0.1.0。
