"""Validate 3 warmups + 30 measured writes per cell. Nearest-rank p95."""
import json
import math
from pathlib import Path
from statistics import median
import sys

if not __debug__:
    raise SystemExit("Requires assertions")
rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
assert len(rows) == 297
print("| Route | B | Open ms | p95 | Write ms | p95 | fsync ms | p95 | REQ | GET B | PUT B | HTTP B | Disk B | RSS KiB |")
print("| --- |" + " ---: |" * 13)
runs = set()
for route in ["N1", "A", "proxy"]:
    run, = {r["run"] for r in rows if r["route"] == route}
    assert run not in runs
    runs.add(run)
    for size in [4096, 1 << 20, 64 << 20]:
        group = [r for r in rows if r["route"] == route and r["size"] == size]
        assert sorted(r["rep"] for r in group) == list(range(33))
        for r in group:
            assert r["warmup"] is (r["rep"] < 3)
            assert r["upload"] == r["download"] == size and r["http_bytes"] > 2*size
            assert r["disk_bytes"] >= size and r["rss_kib"] > 0 and r["requests"] > 0
            assert all(0 < r[k] < math.inf for k in ("open_ms", "write_ms", "sync_ms"))
        sample = [r for r in group if not r["warmup"]]
        def values(k):
            return sorted(r[k] for r in sample)
        cells = [route, size]
        for key in ["open_ms", "write_ms", "sync_ms"]:
            v = values(key)
            cells.extend([f"{median(v):.4f}", f"{v[28]:.4f}"])
        cells.extend([median(values("requests")), size, size, median(values("http_bytes")),
                      max(values("disk_bytes")), max(values("rss_kib"))])
        print("| " + " | ".join(map(str, cells)) + " |")
