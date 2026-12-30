# RustFS xl.meta sync order and the receiving node

[中文](storage.zh-CN.md) · [Four rounds](xl.md) · [Intervals](xl.jsonl.gz) · [Previous method](../arm-trim/storage.md)

## Finding

The node receiving the PUT started temporary metadata sync first. Switching the writer from node 1 to node 2 shifted the lead to node 2. Measure peer dispatch, data preparation and part writes before considering changes to metadata barriers.

Each round used the [pinned RustFS image](../../lab/s3.sh) on a fresh four-node cluster in one ARM64 Linux VM with one Btrfs volume per node. Writers A and B each ran twice. A direct S3 client replaced 1 MiB conditionally after a one-byte edit with full readback and a stale ETag test. Control and trace groups had three warmups and 30 measured PUTs each, reversing order in round two. Control PUT p95 was 39.39 and 40.03 ms through A and 62.21 and 46.30 ms through B. Different measurement times preclude ranking the nodes. Tracing raised median latency by roughly 36–51%. Use the trace only to study timing structure.

## Two kinds of sync

A networkless sidecar with the same UID traced only sync calls in the test process. Descriptor path patterns distinguish temporary and object paths. Raw paths stayed on transient tmpfs. Clip intervals to each PUT and measure the union over all nodes. Exclusive time subtracts the union without a class from the full union. Other operations may overlap. This difference cannot predict savings.

- Across 120 windows there were 480 metadata fdatasync calls in each of the temporary and object classes and 36 in other locations. Median exclusive time was 0.65–0.89 ms for temporary paths and 1.24–1.82 ms for object paths. Because these two classes overlap, their exclusive times cannot be added to reproduce the previous combined metric.
- The order analysis retains 111 windows with two metadata syncs, a part sync and three other expected syncs per node. A contributed 27 and 29 windows and B contributed 28 and 27. All 444 node sequences showed temporary then object sync. In every retained window the first object sync started before the last temporary sync finished. Median overlap ranged from 4.30 to 6.14 ms. The traces show no strict cluster-wide serialization of these two waves.
- The receiving node started temporary sync first in 111 windows and finished object sync last in only seven. Median arrival spread for temporary sync was 7.11–9.78 ms. The median longest such call per window was 2.36–3.50 ms. The local gap between the two calls was 2.96–4.93 ms for the receiving node and 0.33–0.54 ms elsewhere. Each percentile is computed independently and ties count for every matching node.

## Priorities

1. Correlate encoding completion, dispatch, peer receipt, part sync completion and metadata sync start for each request in a local instrumented RustFS build. The current trace cannot separate scheduling, transport, part writes and tracer overhead.
2. Test earlier independent preparation on peers while retaining publication order and acknowledgment conditions. Span minus longest call describes a hypothetical simultaneous start at fixed durations. Device contention could increase durations.
3. Object sync has more exclusive exposure. Trace dependencies between temporary metadata and the final version before attempting coalescing. Verify recovery around rename and response, stale preconditions and durability of acknowledged writes. Similar names alone cannot establish redundancy.

No server changes, sync suppression or power-loss simulation. These PUTs do not measure 64 MiB multipart edits or replace physical multi-host verification.
