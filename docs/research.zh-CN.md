# S3 挂载客户端技术调研

本轮依据上游文档和固定提交的源码。没有运行竞品性能测试，也未验证这些版本与特定 RustFS 镜像的互操作性。要决定是否持续投入，先用已有工具建立基线，再用同一批对象测试本项目。

## 同类工具解决了什么

| 项目 | 实现与限制 | 对首版的影响 |
| --- | --- | --- |
| [s3fs-fuse](https://github.com/s3fs-fuse/s3fs-fuse#limitations) | 普通对象可直接读写，随机修改可能需要重写对象，重命名没有原子保证。[目录代码](https://github.com/s3fs-fuse/s3fs-fuse/blob/06a31e095ecfae4ac948869e054395b873b1bb4d/src/s3fs.cpp#L3781-L4050)包含并发 HEAD 和分页逻辑。 | 作为原生对象对照。分别测纯列名与逐项 stat，检查请求放大。首版不模拟改名。 |
| [rclone mount](https://rclone.org/commands/rclone_mount/) | 目录缓存与 VFS 数据缓存独立。关闭磁盘缓存仍可能命中目录缓存。[读句柄](https://github.com/rclone/rclone/blob/b4c8d8d09880f772cb719d3685d5f2bb628cdd2e/vfs/read.go#L116-L155)能使用 RangeSeek。 | 作为第二个对照。记录两类缓存参数，区分顺序吞吐与跳读代价。 |
| [Mountpoint for Amazon S3](https://github.com/awslabs/mountpoint-s3/blob/0476eae43311c9c83a8cf9d8f9be65fd8974858f/doc/SEMANTICS.md) | 目录遮蔽同名文件。[枚举实现](https://github.com/awslabs/mountpoint-s3/blob/0476eae43311c9c83a8cf9d8f9be65fd8974858f/mountpoint-s3-fs/src/superblock/readdir.rs#L1-L36)区分有序和无序后端。前缀末尾的斜杠会改变排序。 | 借鉴命名语义。首版不依赖后端排序，不假定 AWS 专有能力在 RustFS 可用。 |
| [Goofys](https://github.com/kahing/goofys#current-status) | 为降低开销限制文件语义，例如只支持顺序写入。 | 明列不支持的操作，写入需求延后。 |
| [JuiceFS](https://juicefs.com/docs/community/architecture/) | 元数据引擎组织文件，桶中保存拆分后的块。适合拥有独立命名空间的文件系统。 | 无法用这种布局直接展示用户已有的普通对象，排除为首版架构及等价性能对照。 |

RustFS 官方已提供 [s3fs](https://docs.rustfs.com/en/developer/integration/storage/s3fs) 和 [rclone](https://docs.rustfs.com/en/developer/integration/others/rclone) 挂载指南。[社区讨论](https://github.com/orgs/rustfs/discussions/2420)提出性能需求，但没有足以支撑选型的对比数据。首版要交付的是可复验的只读语义和兼容记录。若现成工具已经满足业务，后续优化应以实测瓶颈为依据。

## 三个会改变设计的边界

1. **不能仅靠 HEAD 判断目录。** RustFS 的 [head_prefix.rs](https://github.com/rustfs/rustfs/blob/0f245115355283e166acfd77c33089c1ca261bcd/rustfs/src/storage/head_prefix.rs#L19-L56) 区分缺失目录标记和存在子对象。用 LIST 探测 `a/`。当页一有 `a`、`a-1`，页二才有 `a/b` 的公共前缀时，先输出文件再去重已太迟。选择有上限的单目录快照。
2. **不能把 S3 token 交给内核当 offset。** [ListObjectsV2](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectsV2.html) 的 token 不透明。[RustFS 解析代码](https://github.com/rustfs/rustfs/blob/0f245115355283e166acfd77c33089c1ca261bcd/rustfs/src/storage/s3_api/bucket.rs#L173-L197)在服务端解码。客户端原样传回，目录句柄独立维护索引。
3. **不能把成功响应直接当成正确字节。** [GetObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html) 定义 Range 和 If-Match。[RustFS GET 路径](https://github.com/rustfs/rustfs/blob/0f245115355283e166acfd77c33089c1ca261bcd/rustfs/src/app/object/get.rs#L2184-L2202) 收集条件头，[条件判断](https://github.com/rustfs/rustfs/blob/0f245115355283e166acfd77c33089c1ca261bcd/rustfs/src/storage/ecfs_extend.rs#L530-L558) 比较 ETag。仍需真机验证匹配、失配、分片上传对象和返回区间。[fuser 读取约定](https://docs.rs/fuser/latest/fuser/trait.Filesystem.html#method.read)说明普通缓冲模式可能把短读补零，必须显式检查响应。

## 可复现的对照实验

- Linux 同一台客户端、同一隔离桶和网络路径。固定镜像摘要、客户端版本、启动参数、并发、内核与 FUSE 版本。用独立进程录制请求类型和字节数，过滤凭据。挂载端仅有只读权限。
- 以 RustFS 官方教程为起点，s3fs 使用只读和 path-style，rclone 使用只读、`--vfs-cache-mode off` 和 `--dir-cache-time 0s`。另保留各自默认缓存的只读组。直接 S3 用相同区间请求作传输参考，不计作 FUSE 对照。
- 固定种子 42 生成 10,001 个 4 KiB 文件、一个 1 GiB 对象及冲突样例。清单保存键、长度与 SHA-256。依次测列名、逐项 stat、顺序复制、1,000 次 64 KiB 随机 pread，分别使用 1 和 8 个读者。冲突样例单独判语义。
- 每组重新挂载后首轮及同挂载重复轮分开记录，各做 5 组，轮换工具顺序。不声称清空服务端缓存。记录首项时间、总耗时中位数、单次读取 p95、MiB/s、峰值 RSS、LIST/HEAD/GET 次数、传输字节与有效字节比、错误和校验结果。
- 校验失败的轮次单列。若逐项 stat 请求偏多，优先评估复用 LIST 元数据；若顺序读受往返时间限制，再评估有界预读。不得用关闭条件读取换取吞吐。

下一步见[架构设计](architecture.zh-CN.md)和[开发任务](v0.1.0.zh-CN.md)。
