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
compare = any(row["tool"] == "rustfs-fuse" for row in rows)
tools = ["direct", "s3fs", "s3fs-v2", "rclone", "rclone-zero"]
if compare:
    tools.insert(0, "rustfs-fuse")
assert len(rows) == 20 * len(tools)
print("# T20 中位数\n" if compare else "# T05 中位数\n")
print(
    "|客户端|读者|轮次|首项 ms|列名 s|stat 完成数|完整轮数|完整 stat s|顺序 MiB/s|随机 MiB/s|随机 p95 ms|随机响应体倍数|峰值 MiB|"
)
print("|---|---:|---|" + "---:|" * 10)


def requests(phase):
    return sum(phase[op] for op in ("GET", "HEAD", "LIST"))


def med(group, k, sub=None):
    return median(r[k][sub] if sub else r[k] for r in group)


for tool in tools:
    for n in (1, 8):
        for cycle in ("first", "repeat"):
            group = [
                r for r in rows if (r["tool"], r["n"], r["cycle"]) == (tool, n, cycle)
            ]
            assert len(group) == 5 and {r["rep"] for r in group} == set(range(5))
            for row in group:
                if tool != "direct":
                    assert 0 < row["stat_completed"] <= 10001
                    assert row["list_s"] >= row["first_ms"] / 1000 > 0
                assert row["rss_kib"] > 0
                for phase in ("seq", "rand"):
                    assert row[phase]["seconds"] > 0
                    if tool == "rustfs-fuse":
                        assert row[phase]["http_errors"] == 0
                        assert row[phase]["GET"] >= {"seq": 1024, "rand": 1000}[phase]
                        assert row[phase]["ratio"] >= 1
                    if tool == "direct":
                        assert row[phase]["ratio"] == 1
                        assert row[phase]["GET"] == {"seq": 1024, "rand": 1000}[phase]

            fields = ["—"] * 5
            if tool != "direct":
                full = [r["stat_s"] for r in group if r["stat_completed"] == 10001]
                fields = [
                    med(group, "first_ms"),
                    med(group, "list_s"),
                    med(group, "stat_completed"),
                    len(full),
                    median(full) if full else "—",
                ]
            fields.extend(
                [
                    med(group, "seq", "mib_s"),
                    med(group, "rand", "mib_s"),
                    med(group, "rand", "p95_ms"),
                    med(group, "rand", "ratio"),
                    med(group, "rss_kib") / 1024,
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


if compare:
    print("\n## rustfs-fuse 元数据与传输量\n")
    print("|读者|轮次|列名 LIST 次数|顺序 GET 次数|随机 GET 次数|顺序响应体倍数|")
    print("|---:|---|---:|---:|---:|---:|")
    for n in (1, 8):
        for cycle in ("first", "repeat"):
            group = [
                r for r in rows
                if (r["tool"], r["n"], r["cycle"]) == ("rustfs-fuse", n, cycle)
            ]
            print(
                f"|{n}|{cycle}|{med(group, 'listing', 'LIST')}|"
                f"{med(group, 'seq', 'GET')}|{med(group, 'rand', 'GET')}|"
                f"{med(group, 'seq', 'ratio'):.6f}|"
            )

    print("\n## 枚举与 stat 的请求成本\n")
    print("|客户端|读者|轮次|枚举总请求|每次 stat 请求数|")
    print("|---|---:|---|---:|---:|")
    for tool in tools:
        if tool == "direct":
            continue
        for n in (1, 8):
            for cycle in ("first", "repeat"):
                group = [
                    r for r in rows
                    if (r["tool"], r["n"], r["cycle"]) == (tool, n, cycle)
                ]
                listing = median(requests(r["listing"]) for r in group)
                cost = median(requests(r["stat"]) / r["stat_completed"] for r in group)
                print(f"|{tool}|{n}|{cycle}|{listing}|{cost:.3f}|")
