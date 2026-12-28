"""Validate paired P03 counts and print a Markdown table (one file per run)."""
import json
import sys
from pathlib import Path
from statistics import median

modes = {"serial": "单读者", "same": "同一文件", "distinct": "不同文件"}
runs = []
for path in sys.argv[1:]:
    run = {}
    for line in Path(path).read_text().splitlines():
        if not line.startswith("{"):
            continue
        row = json.loads(line)
        if "enabled" not in row:
            continue
        key = (row["mode"], row["op"], row["enabled"])
        assert key not in run
        assert row["calls"] == (32 if row["mode"] == "serial" else 256)
        wire = row["head"] + row["listing"]
        assert wire > 0 and wire + row["joined"] == row["logical"]
        assert row["enabled"] or not row["joined"]
        run[key] = wire
    assert len(run) == 12
    runs.append(run)
assert runs

print("|负载|操作|关闭中位数|开启中位数|开启范围|请求减少|")
print("|---|---|---:|---:|---:|---:|")
for mode, name in modes.items():
    for op in ("stat", "fstat"):
        off = median(run[mode, op, False] for run in runs)
        counts = [run[mode, op, True] for run in runs]
        on = median(counts)
        print(f"|{name}|{op}|{off}|{on}|{min(counts)}–{max(counts)}|{1-on/off:.1%}|")
