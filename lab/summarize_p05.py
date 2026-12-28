"""Validate five paired rounds of metadata and reads before publishing medians."""
import json
import sys
from pathlib import Path
from statistics import median

TOOLS = ("base", "p03", "p04")
READERS = (1, 8)
CYCLES = ("first", "repeat")
ROUNDS = range(5)


def requests(counts):
    assert counts["http_errors"] == 0
    return sum(counts[k] for k in ("HEAD", "GET", "LIST"))


def validate(rows, reads_only):
    cycles = CYCLES if reads_only else (*CYCLES, "full")
    expected = {(t, n, c, r) for t in TOOLS for n in READERS for c in cycles for r in ROUNDS}
    for row in rows:
        key = row["tool"], row["n"], row["cycle"], row["rep"]
        assert key in expected, key
        expected.remove(key)
        if not reads_only:
            assert row["list_s"] >= row["first_ms"] / 1000 > 0
            assert requests(row["listing"]) >= 11
            assert 0 < row["stat_completed"] <= 10001 and row["stat_s"] > 0
            assert requests(row["stat"]) > 0
        if row["cycle"] == "full":
            assert row["stat_completed"] == 10001
            if row["n"] == 8:
                assert requests(row["same_key"]) > 0
            continue
        assert row["rss_kib"] > 0 and row["rand"]["p95_ms"] > 0
        for phase, count, size in (("seq", 1024, 1024), ("rand", 1000, 62.5)):
            io = row[phase]
            assert requests(io) >= io["GET"] >= count
            assert io["seconds"] > 0 and io["mib_s"] == size / io["seconds"]
            assert io["ratio"] == io["body"] / size / 2**20 >= 1
    assert not expected, expected


def main(path, reads_only):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    validate(rows, reads_only)

    def group(tool, n, cycle):
        return [r for r in rows if (r["tool"], r["n"], r["cycle"]) == (tool, n, cycle)]

    if not reads_only:
        print("## 五秒窗口\n")
        print("|版本|读者|轮次|首项 ms|列名 ms|完成数|请求/stat|完整轮数|")
        print("|---|---:|---|---:|---:|---:|---:|---:|")
        for n in READERS:
            for c in CYCLES:
                for t in TOOLS:
                    g = group(t, n, c)
                    first = median(r["first_ms"] for r in g)
                    listing = median(r["list_s"] for r in g) * 1000
                    done = median(r["stat_completed"] for r in g)
                    calls = median(requests(r["stat"]) / r["stat_completed"] for r in g)
                    full = sum(r["stat_completed"] == 10001 for r in g)
                    print(f"|{t}|{n}|{c}|{first:.2f}|{listing:.2f}|{done}|{calls:.3f}|{full}|")

        print("\n## 独立完整遍历及同键竞争\n")
        print("|版本|读者|列名及 stat 秒|列名及 stat 总请求|同键 256 次 stat 请求|")
        print("|---|---:|---:|---:|---:|")
        for n in READERS:
            for t in TOOLS:
                g = group(t, n, "full")
                elapsed = median(r["list_s"] + r["stat_s"] for r in g)
                calls = median(requests(r["listing"]) + requests(r["stat"]) for r in g)
                same = median(requests(r["same_key"]) for r in g) if n == 8 else "—"
                print(f"|{t}|{n}|{elapsed:.3f}|{calls}|{same}|")
        print()

    print("## 数据读取\n")
    print("|版本|读者|轮次|顺序 MiB/s|随机 MiB/s|随机 p95 ms|顺序响应倍数|随机响应倍数|峰值 MiB|")
    print("|---|---:|---|---:|---:|---:|---:|---:|---:|")
    warnings = []
    for n in READERS:
        for c in CYCLES:
            for t in TOOLS:
                g = group(t, n, c)
                metrics = [median(r[phase][key] for r in g) for phase, key in (
                    ("seq", "mib_s"), ("rand", "mib_s"), ("rand", "p95_ms"),
                    ("seq", "ratio"), ("rand", "ratio"))]
                metrics.append(median(r["rss_kib"] for r in g) / 1024)
                print(f"|{t}|{n}|{c}|" + "|".join(
                    f"{x:.6f}" if i in (3, 4) else f"{x:.3f}"
                    for i, x in enumerate(metrics)) + "|")
                if t == "base":
                    base = metrics
                    continue
                for i, label in enumerate(("顺序吞吐", "随机吞吐", "随机 p95", "顺序读放大", "随机读放大")):
                    change = metrics[i] / base[i] - 1
                    if (change if i >= 2 else -change) > .10:
                        warnings.append(f"- {t}，{n} 读者，{c}，{label} {change:+.1%}")
    print("\n## 相对同组 base 退化超过 10% 的读指标\n")
    print("\n".join(warnings) or "无。")


if __name__ == "__main__":
    main(Path(sys.argv[1]), "--reads-only" in sys.argv[2:])
