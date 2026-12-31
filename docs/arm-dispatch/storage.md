# RustFS peer dispatch and part preparation

[中文](storage.zh-CN.md) · [Tables](prepare.md) · [Samples](prepare.jsonl.gz) · [Previous metadata trace](../arm-meta/storage.md)

## Scope

Run the [pinned image](../../lab/s3.sh) in a local ARM64 Linux VM. Each fresh cluster had four RustFS nodes with one Btrfs volume each. Writers A and B target nodes 1 and 2. A direct S3 client changed one byte with a same-size conditional PUT, checked full readback after each edit and verified rejection of a stale ETag. Each route ran twice at 1 MiB and once at 8 MiB. Control and trace groups each had three warmups and 30 measurements with alternating order. Larger objects ran later and host load may differ.

Only disposable containers were traced. Retain sync calls and successful writable openat events with O_CREAT and a recognized path class. Raw paths stay on ephemeral tmpfs. The archive stores labels and intervals relative to the PUT start. Compute the median of three peers minus the receiver per request before taking the median per round. Require unique ordered part, temporary metadata and object metadata fdatasync intervals on each node to compare timing. Missing opens remain unobserved.

## 1 MiB requests

- In all 120 trace windows the receiver started both part and temporary metadata sync first. Only the receiver had identifiable create-style part opens. Median start was 6.13–6.66 ms, duration 0.015–0.022 ms and time from open completion to part sync start 0.15–0.29 ms. This probe cannot establish peer open times.
- Peer part sync started 6.98–7.37 ms after the receiver, with only 0.09–0.17 ms median spread among peers. The lag reached 8.43–8.88 ms at part sync completion then shrank to 4.41–5.92 ms at temporary metadata sync start. All 360 peer windows contained temporary-path fsync between these calls. None of the 120 receiver windows did. The receiver still spent 5.11–5.57 ms between them.
- Untraced PUT p95 was 25.76–31.41 ms. Tracing raised median time by 21–35%. Runnable wait sums across threads, and device metrics cover the guest. The roughly 7 ms gap cannot be interpreted as RPC time or attainable savings.

## 8 MiB follow-up and priorities

Untraced PUT p95 was 60.09 ms through A and 73.81 ms through B. The receiver again started part and temporary metadata sync first in all 60 traces. Time before its first part open rose to 27.89–29.89 ms and open completion to part sync start rose to 6.77–7.06 ms. Peers began part sync 9.50–9.88 ms behind the receiver with just 0.16–0.18 ms spread among themselves. By part sync completion the lag reached 12.66–15.89 ms. These are per-round medians and cannot be added to estimate p95.

1. Break down work before the first part open. This includes client, proxy and server time. Correlate first byte, body completion, validation, encoding and shard readiness by request. If a whole-object wait exists, test bounded pipelining of ready shards with explicit memory limits.
2. Peers reach part sync at similar times. Instrument queue entry, dequeue, dispatch and remote write completion to check for a shared wait. Increasing concurrency alone has no demonstrated benefit here.
3. The gap widens during large-object sync. Repeat on independent disks, separate queue and service time and verify temporary directory recovery dependencies. No server changes were made. Timing alone cannot justify combining barriers. A shared VM cannot measure host-to-host traffic, physical durability or independent fault domains.
