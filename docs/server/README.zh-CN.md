# RustFS 1.1.0 · 修改一个字节的服务端成本

[English](README.md) · [测量表](summary.md) · [样本](raw.jsonl) · [原生运行](https://github.com/dalexhu/rustfs-fuse/actions/runs/52412012611) · [FUSE 策略](../w17/smart.zh-CN.md) · [并发和编码](sweep.zh-CN.md)

**客户端节省上传流量，服务端可能付出更高代价。** 在同机四节点中，64 MiB 对象仅改一个 8 MiB 分块，复制方案的容器 CPU 总耗时中位数为条件 PUT 的 2.47–2.67 倍。节点发送量中位数从约 64 升至 109 MiB，接收量从约 128 降至 117 MiB。内部流量在发送端和接收端各计一次，两者相加会重复计算。此处无法推算磁盘写入量或跨地域流量。

| 路径 | PUT p95 毫秒，两轮 | 复制 p95 毫秒 | PUT CPU p50 毫秒 | 复制 CPU p50 毫秒 |
|---|---|---|---|---|
| 单节点 | 332 / 319 | 145 / 131 | 290 / 297 | 256 / 257 |
| 直连 A | 251 / 242 | 358 / 291 | 358 / 365 | 894 / 901 |
| 代理 | 275 / 270 | 392 / 340 | 365 / 393 | 977 / 1049 |

D1 两批各四个分块的阶段 p50 为 219–250 毫秒，创建约 8 毫秒，完成约 41–43 毫秒。各阶段独立取中位数。优先分析分块传输和编码。N1 的 SDK 测试中，复制同时降低延迟和 CPU。FUSE 客户端还需持久化分块进度，传输实现也不同。仅在同一路径、同轮内比较两种方式。

[1.1.0 源码](https://github.com/rustfs/rustfs/blob/6fcef9a75995e4e97ac5c65b07c06ab853b0b8af/rustfs/src/app/multipart_usecase/upload_part_copy.rs#L601-L718)打开源流并将读取器传给 put_object_part。[存储路径](https://github.com/rustfs/rustfs/blob/6fcef9a75995e4e97ac5c65b07c06ab853b0b8af/crates/ecstore/src/set_disk/ops/multipart.rs#L4884-L4919)包含分片编码和完整性处理。标签提交与 D1 版本后缀一致。这些环节可能增加开销，容器计数无法归因到具体函数。下一步建议在物理集群保持负载一致，改变分块并发度并采集阶段直方图、CPU 和尾延迟。

## 方法和局限

server 套件使用[固定镜像](../../lab/s3.sh)和临时 Linux x86_64 运行器。D1 四个容器各有四个 tmpfs 盘。A 固定入口，代理经过网关。每条路径重建两轮，每轮轮换四种操作，各 33 次，剔除前三次。792 次操作均在计时外按条件回读并逐字节核对、检查未完成上传及条件删除。D1 从节点 D 读取。empty 和 small 将 4 KiB 替换为零或 4096 字节。PUT 和 copy 轮换分块修改一个字节后替换 64 MiB。复制使用七个有条件的范围复制、一个上传和有条件的完成请求。测试不经过 FUSE。

p50 和最近秩 p95（30 个样本第 29 位）为 SDK 墙钟耗时。CPU 汇总 RustFS 容器 cgroup v2 用量增量。网络统计采用 N1 共享命名空间的回环接口和 D1 各节点 eth0。未标分位的列均为中位数。采样窗口比 SDK 耗时多约 5–8 毫秒，含控制消息和读取计数器。后台活动和采样进程会影响结果，尤其是小 PUT 的 CPU。未获得函数级跟踪，也未验证跨主机环境。

在仓库根目录使用 Python 3.10+ 复算。新实验可触发 native.yml 的 server 套件，改用下载目录、对应运行 ID 和提交。

```bash
python3 -B lab/commit_cost.py server docs/server/raw.jsonl --run 52412012611 \
  --commit 027d20343e045bd34c4c4c156a106a2a323be530 | diff - docs/server/summary.md
```

[同步、磁盘和调度成本](../arm-stability/storage.zh-CN.md) · [发布评估](../arm-stability/release.zh-CN.md)
