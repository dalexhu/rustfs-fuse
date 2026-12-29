"""Replay matched controls and the intervals inside each rank-29 observation."""
from collections import Counter
from pathlib import Path
from statistics import median
import sys

from cycle_check import samples, faults, parse
from pipeline_check import load, compare, change
from summarize_w16 import evaluate, p95
from sparse_cost import line


def header(*cols):
    line(*cols)
    line(*["---"]*len(cols))


def spans(row):
    edit, send, retire = row["dirs"]
    first = row["first"][0] if "first" in row else row["opening"]["temp"]
    t = row["trace"]
    proxy = row["upstream_ms"]
    return [first, edit, send, retire, t["sync"], t["put"], *(x*10**6 for x in proxy)]


def barriers(buffered=False):
    mode,control = ("buffered","barrier") if buffered else ("barrier","direct")
    previous = load(f"docs/w16/{control}.jsonl.gz", control)
    current = load(f"docs/w16/{mode}.jsonl.gz", mode)
    compare(previous,current,barrier=not buffered,buffered=buffered)
    labels = ("Editing temp","Editing dir","Sending dir","Retire dir","Draft sync","PUT","Upstream header","Upstream full")
    print("\n## Median of cell p95s (ms) / 各组 p95 中位数（毫秒）\n")
    header("Op","Mode",*labels)
    for op in ("byte","short","empty","rewrite"):
        for method in (control,"w16"):
            cells = [list(zip(*(spans(r) for r in group[method])))
                     for k,group in current.items() if k[1]==op]
            line(op,method,*(median(p95(c[i]) for c in cells)/1e6 for i in range(len(labels))))
    print("\n## Rank 29 of total for old and new misses (ms) / 超限组第 29 位（毫秒）\n")
    header("Route","Op","Round","Bytes","Mode","Rep","Total","Open","Write","Sync",*labels)
    for key, group in current.items():
        if evaluate(previous[key])[2] and evaluate(group)[2]:
            continue
        for method in ("base",control,"w16"):
            row = sorted(group[method],key=lambda r:r["ns"]["total"])[28]
            values = [row["ns"][f]/1e6 for f in ("total","open","write","sync")]
            extra = (["—"]*6+row["upstream_ms"] if method=="base" else [x/1e6 for x in spans(row)])
            line(*key,method,row["rep"],*values,*extra)
    print("\n## Directory sync and PUT outliers / 目录同步与 PUT 长尾\n")
    header("Mode","Saves","First temp ≥10 ms","Any dir ≥10 ms","PUT ≥10 ms","Upstream ≥10 ms","Both dir and upstream ≥10 ms")
    for method in (control,"w16"):
        rows = [r for g in current.values() for r in g[method]]
        flags = [(spans(r)[0]>=10**7,max(r["dirs"])>=10**7,r["trace"]["put"]>=10**7,r["upstream_ms"][1]>=10)
                 for r in rows]
        line(method,len(rows),*map(sum,zip(*flags)),sum(d and u for _,d,_,u in flags))


def bulk():
    batches = [parse(s) for s in Path("docs/w17/bulk.jsonl").read_text().splitlines()]
    header("Route","Round","Control","Open p95 Δ %","Fsync p95 Δ %","Total p95 Δ %",
           "CPU Δ %","RX Δ %","TX Δ %","RX+TX Δ %")
    for b in batches:
        faults(b)
        groups = samples(b,True)
        def metrics(rows):
            def cost(*keys):
                return median(sum(n[k] for n in r["nodes"] for k in keys) for r in rows)
            return [*(p95([r[k] for r in rows]) for k in ("open_ns","sync_ns","ns")),
                    cost("cpu_us"),cost("rx"),cost("tx"),cost("rx","tx")]
        for control in ("base","put","dsync"):
            line(b["route"],b["round"],control,
                 *(change(a,bv) for a,bv in zip(metrics(groups[control]),metrics(groups["bulk"]))))
    print("\n## Pre-cleanup pending uploads / 清理前残留分块上传\n")
    header("Step","Injection","Cases","Pending")
    counts = Counter()
    for b in batches:
        for check in b["checks"][2:14]:
            _,_,step,fault,*_,pending = check.split()
            counts[step,fault]+=int(pending)
    for key,n in counts.items():
        line(*key,len(batches),n)


if __name__=="__main__":
    {"bulk":bulk,"barrier":barriers,"buffered":lambda:barriers(True)}[sys.argv[1]]()
