"""Check all twenty one-byte edits at each size before reporting statistics."""
import json
from pathlib import Path
from statistics import median
import sys

sizes = (4096, 1 << 20, 64 << 20)
rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
assert len(rows) == 60
assert {(r["size"], r["rep"]) for r in rows} == {(s, i) for s in sizes for i in range(20)}
print("|对象 B|打开 ms|写 1 B ms|fsync ms|fsync p95 ms|下载 B|上传 B|HTTP 合计 B|请求数|暂存峰值 B|RSS 峰值 KiB|")
print("|" + "---:|" * 11)
for size in sizes:
    group = [r for r in rows if r["size"] == size]
    for r in group:
        assert r["upload"] == r["download"] == size
        assert r["disk_bytes"] >= size and r["rss_kib"] > 0
        assert r["http_bytes"] > size * 2 and r["requests"] > 0
        assert min(r[k] for k in ("open_ms", "write_ms", "sync_ms")) > 0
    op, wr, sync, wire, count = (median(r[k] for r in group) for k in (
        "open_ms", "write_ms", "sync_ms", "http_bytes", "requests"))
    p95 = sorted(r["sync_ms"] for r in group)[18]
    disk = max(r["disk_bytes"] for r in group)
    rss = max(r["rss_kib"] for r in group)
    print(f"|{size}|{op:.3f}|{wr:.3f}|{sync:.3f}|{p95:.3f}|{size}|{size}|{wire:.1f}|{count:g}|{disk}|{rss}|")
