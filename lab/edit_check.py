"""Compare individual D1 and N1 cells without pooling hosts or rounds."""
from pathlib import Path
from statistics import median

from sparse_cost import fuse, line, p95, parse, ROUTES


def load(name):
    groups = {}
    for row in Path(f"docs/w17/{name}.jsonl").read_text().splitlines():
        b = parse(row)
        key = b["route"], b["round"]
        assert key not in groups
        groups[key] = fuse(b, wave=name == "wave", dsync=name == "dsync")
    assert set(groups) == {(r, n) for r in ROUTES for n in (1, 2)}
    return groups


def compare(previous, current):
    assert previous.keys() == current.keys()
    line("Route", "Round", "Old wave vs PUT %", "Current wave vs PUT %",
         "Dsync vs PUT %", "Dsync vs wave %", "Status")
    line(*["---"]*7)
    for key, group in current.items():
        old, new = [{k: p95([r["ns"] for r in rows]) for k, rows in g.items()}
                    for g in (previous[key], group)]
        prior = 10*old["wave"] <= 11*old["put"]
        ok = 10*new["dsync"] <= 11*new["put"]
        status = ("pass_both" if ok else "new") if prior else ("clear" if ok else "persistent")
        line(*key, 100*(old["wave"]/old["put"]-1), 100*(new["wave"]/new["put"]-1),
             100*(new["dsync"]/new["put"]-1), 100*(new["dsync"]/new["wave"]-1), status)
    print("\n## Editing record / 首次写入日志（ms）\n")
    line("Route", "Round", "Mode", "Temp p95", "Install p95", "Combined p50",
         "Combined p95", "Temp at total rank 29", "Install at total rank 29")
    line(*["---"]*9)
    for key, group in current.items():
        for mode in ("wave","dsync"):
            rows = group[mode]
            temp = [r["edit_ns"] for r in rows]
            install = [r["install_ns"] for r in rows]
            total = [a+b for a,b in zip(temp,install)]
            ranked = sorted(rows, key=lambda r:r["ns"])[28]
            line(*key, mode, p95(temp)/1e6, p95(install)/1e6, median(total)/1e6,
                 p95(total)/1e6, ranked["edit_ns"]/1e6, ranked["install_ns"]/1e6)


if __name__ == "__main__":
    compare(load("wave"), load("dsync"))
