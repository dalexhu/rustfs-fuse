# T19 故障和卸载验证

在 [M4 实验环境](../m4.zh-CN.md) 从仓库根目录运行。仅使用临时 RustFS 容器和隔离的回环代理。需要 Linux FUSE 和 Docker 设备权限。

```sh
docker build -t local/rff-m1:dev lab
bash lab/s3.sh faults
```

[测试脚本](../../lab/faults.py) 在实际挂载的条件 GET 路径注入异常，每次恢复后重新打开并确认能读。下表为 [Linux ARM64 实测](linux-arm64.txt)，耗时从应用发起 pread 开始计时。

| 故障 | errno | HTTP 请求数 |
| --- | --- | ---: |
| 403 | EACCES | 1 |
| 404（已经打开） | ESTALE | 1 |
| 429 | EAGAIN | 2 |
| 500、503 | EIO | 各 2 |
| 响应体只发送 1 字节即断开 | EIO | 2 |
| 延迟 12 秒 | ETIMEDOUT，约 10 秒 | 1 |

20 轮独立进程在同一挂载点运行。前 19 轮交替使用 fusermount3 和 SIGTERM。最后一轮在 500 ms 延迟读期间执行 fusermount3 -uz，挂载点先消失，已打开的描述符仍收到正确数据，进程约 517 ms 后退出。

初次测试发现最后一轮会话销毁时还存在一个未收到 release 的文件句柄。现在销毁时关闭句柄表，拒绝迟到的打开请求，已借出的引用可继续完成读取。启用 RUSTFS_FUSE_LAB_STATS 时单独记录清理前后的数量。复测 20 轮退出码均为零，无残留挂载，清理后文件与目录句柄数及执行器任务数均为零。

卸载前单次采样均为 10 个文件描述符、18 个线程，RSS 为 18,776–19,320 KiB。每轮重启进程，未验证同一进程长期运行的内存趋势。
