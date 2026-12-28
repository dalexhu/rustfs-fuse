# v0.1.0 架构设计

目标是单个前台进程将一个稳定的 RustFS 桶只读挂载到 Linux。保留对象键，无需部署元数据服务。仅支持挂载用户访问。暂不支持写入、跨客户端快照、后台守护、CSI、macOS、mmap 保证或持久化缓存。[调研依据](research.zh-CN.md)

## 进程和模块

首版用一个 Cargo 包，核心逻辑放在 lib，main 仅负责组装。图中是拟建模块，尚无可执行程序。

```text
Linux VFS → /dev/fuse → fuse (fuser) → fs (namespace, inode, handles, read)
                            │                    ↓
                        reply once         store (ReadStore)
                                                 ↓
cli → config → session → bounded executor → s3 (Tokio + aws-sdk-s3) → RustFS
```

| 模块 | 边界与不变量 |
| --- | --- |
| cli / config | 计划命令 `rustfs-fuse mount BUCKET MOUNTPOINT --endpoint URL --region REGION`。默认 path-style，SDK 凭据链，禁止 URL 内置凭据。校验空挂载目录，拒绝非空目录、用户信息、查询串和片段。默认 HTTPS，本地实验的 HTTP 需显式开启。 |
| session / fuse | 挂载只读、nodev、nosuid、noexec、default_permissions，禁用 allow_other 和 writeback。目录 0555、文件 0444，uid/gid 取挂载者。适配 FUSE 请求、错误码和生命周期。 |
| fs | 只持有领域类型，无 SDK 类型。namespace 负责键规则和目录合并，inode 负责身份，handles 管理打开状态，read 负责区间与响应验证。 |
| store | 只暴露 `list(prefix, delimiter, token, limit) → Page`、`head(key) → Meta`、`range(key, start, end_inclusive, if_match) → RangeReply`。Page 包含对象、公共前缀及截断状态。测试用脚本化替身注入延迟、异常页和短流。 |
| s3 | 唯一依赖 SDK 的存储适配器。保留状态码、ETag、Content-Range、长度及错误类别，限制响应体大小。接口不提供写入方法。 |

## 目录、路径和 inode

1. 根 inode 为 1。组件按原始 UTF-8 字节区分大小写，不做 Unicode 归一化或二次 URL 解码。拒绝空组件、点段、NUL、斜杠和超过 255 字节的名字。非法用户输入返回 EINVAL 或 ENAMETOOLONG。非法远端项跳过并计数，不把对象键拼成本地路径。隐藏非法后代时仍可能看到合法的空父前缀。
2. `lookup(parent, name)` 构造键 K，先 LIST 前缀 `K/`（无 delimiter，limit=1），有对象就返回目录，否则 HEAD K。探测失败不能解释为不存在。目录胜过文件。以斜杠结尾的非空对象也仅展示为目录，其负载只能通过 S3 读取。根和虚拟目录使用固定挂载时间，普通文件取对象时间和长度。
3. `opendir` 建立句柄。首次 `readdir` 以当前前缀和分隔符 `/` 拉完所有页，忽略自身标记，合并 Contents 与 CommonPrefixes。去掉目录结尾斜杠后按名字去重，目录优先，冲突计数并限频告警。按字节排序，前置 `.` 和 `..`。截断页缺 token、token 循环或前缀越界立即报 EIO。失败不发布半份目录。
4. 每个目录句柄保留不可变数组，offset 0 从头开始，索引 i 的下一 cookie 为 i+1。缓冲区满时未写入条目留给下次请求。等于长度返回 EOF，越界返回 EINVAL。`releasedir` 回收。不同句柄可看到不同结果，分页期间远端变化不保证一致。
5. 初版选择完整单目录枚举，以首项延迟换取跨页冲突正确性和可回退的 offset。拟限每句柄 50,000 项、全局目录预算 64 MiB（含构建中条目、键、token 和索引，扩容前计费）。超项返回 EOVERFLOW，预算不足返回 ENOMEM，不静默截断。大目录流式实现留待实测。
6. inode 以完整键和类型索引，单调分配且挂载期不复用。普通 readdir 不增加 lookup 引用，快照持有条目引用。成功 lookup 增加 nlookup，forget 扣减，打开句柄独立持有引用。子节点保留父节点，全部引用归零才回收，根常驻。限制活跃节点与句柄数，耗尽时拒绝新分配。首版不用 readdirplus。

## 文件读取与一致性

- `getattr` 对文件重新 HEAD，属性和目录项 TTL 初值为零。`open` 只接受只读模式，重新 HEAD，记录键、长度 L 和原始强 ETag。无有效 ETag 则 EIO。使用 FUSE direct I/O 避免旧页缓存跨句柄污染，代价是增加请求量并限制 mmap。禁用客户端预读和磁盘缓存。
- `read(fh, off, n)` 先检查句柄和偏移。负数 EINVAL，零长度或 off ≥ L 返回空。令 m = min(n, L − off)，用检查过的整数运算构造闭区间 [off, off+m−1]。按协商大小分段，每段均使用同一 If-Match，保留引号。
- 要求 206、匹配的 ETag、准确起止与总长、实际字节数等于预期。限制流读取到预期值加一字节以识别溢出。任何段失败时丢弃本次请求数据。旧句柄遇到 412、删除、区间失效或 ETag 改变时标记过期，后续读返回 ESTALE，重新打开才能读取新内容。不得降级为无条件 GET。
- ETag 是条件校验器。相同 ETag 的变化、EOF 后追加及已经返回的数据不提供快照保证。通过测试桶中同长度替换、不同长度替换和分片对象检查实际行为。

## 并发与故障

fuser 回调将拥有所有权的请求与回复交给有界执行器，拒绝时立即回复 EAGAIN。forget 等无需回复的操作单独处理。先验证选定 fuser 版本的回复类型与线程约束。每个需回复的请求只完成一次，错误和取消路径也由同一回复守卫收尾。禁止持表锁等待网络。并发初始化同一目录只构建一次，不同句柄可独立推进。

初始实验参数为队列 128、并发 S3 请求 16、单次 FUSE 读上限 1 MiB、活跃 inode 100,000、句柄 4,096。读取前取得字节预算，全部在途读取合计最多 32 MiB。SDK 总尝试最多 2 次，仅重试瞬态错误，单请求含排队和重试限 10 秒，目录构建整体限 60 秒。参数需经[任务清单](v0.1.0.zh-CN.md)实测，预算不等于进程 RSS 上限。

| 条件 | 对应用的结果 |
| --- | --- |
| 正常查找不存在 / 无访问权限 | ENOENT / EACCES，403 不推断为不存在 |
| 旧文件句柄 404、412、416 / 未知句柄 | ESTALE / EBADF |
| 远端超时 / 临时限流耗尽 | ETIMEDOUT / EAGAIN |
| 格式错误、意外 200、短流、其他服务错误 | EIO，记录类别和请求 ID |
| 写操作 / 不支持的扩展 | EROFS 或内核拒绝 / EOPNOTSUPP |

启动时用只读 LIST 验证桶访问。收到 SIGINT、SIGTERM 或外部卸载后停止接收，取消排队请求，限时排空在途任务，释放句柄并卸载。挂载失败或卸载失败返回非零退出码。日志只记操作、耗时、字节、错误类别与请求 ID，禁止打印凭据、签名、原始键和完整 URL。

## 需要先验证的决策

- 固定 RustFS 镜像必须同时通过 Range、If-Match 和分页测试。若不满足，记录不兼容版本并阻断发布。
- 若 SDK 无法直接暴露状态码，评估响应拦截器。若异步回复无法移交，先用小规模线程池验证有界同步桥接。两者都需要故障测试。
- 目录预算、时间限制和 direct I/O 均为初始选择。以实测首项延迟、RSS 和读吞吐决定下一版调整。
