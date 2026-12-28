"""Validate a complete benchmark matrix before printing medians."""

import json
import sys
from pathlib import Path
from statistics import median

folder = Path(sys.argv[1])
manifest = (folder / "manifest.txt").read_text().splitlines()
assert len(manifest) == 10005
assert len({line.split()[0] for line in manifest}) == 10005
assert manifest[-1].split()[:2] == ["large", "1073741824"]
rows = [json.loads(s) for s in (folder / "raw.jsonl").read_text().splitlines()]
assert len(rows) == 100
print("# T05 中位数\n")
print(
    "|客户端|读者|轮次|首项 ms|列名 s|stat 完成数|完整轮数|完整 stat s|顺序 MiB/s|随机 MiB/s|随机 p95 ms|随机响应体倍数|峰值 MiB|"
)
print("|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
for tool in ["direct", "s3fs", "s3fs-v2", "rclone", "rclone-zero"]:
    for n in (1, 8):
        for cycle in ("first", "repeat"):
            group = [
                r for r in rows if (r["tool"], r["n"], r["cycle"]) == (tool, n, cycle)
            ]
            assert len(group) == 5 and {r["rep"] for r in group} == set(range(5))
            for row in group:
                for phase in ("seq", "rand"):
                    assert row[phase]["seconds"] > 0
                    if tool == "direct":
                        assert row[phase]["ratio"] == 1
                        assert row[phase]["GET"] == {"seq": 1024, "rand": 1000}[phase]

            def med(k, sub=None):
                return median(r[k][sub] if sub else r[k] for r in group)

            fields = ["—"] * 5
            if tool != "direct":
                full = [r["stat_s"] for r in group if r["stat_completed"] == 10001]
                fields = [
                    med("first_ms"),
                    med("list_s"),
                    med("stat_completed"),
                    len(full),
                    median(full) if full else "—",
                ]
            fields.extend(
                [
                    med("seq", "mib_s"),
                    med("rand", "mib_s"),
                    med("rand", "p95_ms"),
                    med("rand", "ratio"),
                    med("rss_kib") / 1024,
                ]
            )
            print(
                "|"
                + "|".join(
                    f"{x:.3f}" if isinstance(x, float) else str(x)
                    for x in [tool, n, cycle, *fields]
                )
                + "|"
            )
