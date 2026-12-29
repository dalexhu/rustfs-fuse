"""Attribute truncating-open waits to observable intervals without summing concurrent spans."""
from statistics import median
from collections import Counter

from pipeline_check import load, compare
from summarize_w16 import evaluate, p95
from sparse_cost import line


def components(row):
    t = row["trace"]
    phases = {"open":row["ns"]["open"], "write":row["ns"]["write"], "prepare":t["prepare"],
              "intent":t["intent"], "put":t["put"], "cleanup":t["ack"]+t["finish"]}
    if "opening" in row:
        o = row["opening"]
        # Attribute only the critical overlapping branch, never count both.
        phases.pop("open")
        phases["open-other"] = row["ns"]["open"]-o["overlap"]-o["install"]
        phases["install"] = o["install"]
        phases["open-check" if o["remote"] >= o["temp"] else "open-temp"] = max(o["remote"],o["temp"])
        phases["open-gap"] = o["overlap"]-max(o["remote"],o["temp"])
    if t["sync"] >= t["guards"]:
        phases["draft"] = t["sync"]
        phases["prepare"] -= t["sync"]
    return phases


def report(previous, current):
    compare(previous,current,direct=True)
    print("\n## Median of cell p95s / 各组 p95 的中位数（ms）\n")
    line("Route","Mode","Truncation cells","Open","Remote","Temp","Overlap","Install","Open other","Draft sync")
    line(*["---"]*10)
    for route in ("N1","A","proxy","All"):
        for method in ("paired","w16"):
            batch = [group[method] for k,group in current.items() if k[1]!="byte" and route in ("All",k[0])]
            def stats(row):
                o = row["opening"]
                return (row["ns"]["open"],o["remote"],o["temp"],o["overlap"],o["install"],
                        row["ns"]["open"]-o["overlap"]-o["install"],row["trace"]["sync"])
            metrics = [[p95(col) for col in zip(*map(stats,rows))] for rows in batch]
            line(route,"direct" if method=="w16" else method,len(batch),
                 *(median(column)/1e6 for column in zip(*metrics)))
    print("\n## Total rank 29 for prior or current misses / 新旧超限组总耗时第 29 位（ms）\n")
    line("Route","Op","Round","Bytes","Mode","Rep","Total","Open","Remote","Temp","Overlap","Install",
         "Write","Draft","Prepare","Intent","PUT","Cleanup")
    line(*["---"]*18)
    for k,group in current.items():
        if evaluate(group)[2] and evaluate(previous[k])[2]:
            continue
        for method in ("paired","w16"):
            r = sorted(group[method],key=lambda r:r["ns"]["total"])[28]
            t = r["trace"]
            o = r.get("opening",{})
            line(*k,"direct" if method=="w16" else method,r["rep"],r["ns"]["total"]/1e6,
                 r["ns"]["open"]/1e6,*(o[f]/1e6 if o else "—" for f in ("remote","temp","overlap","install")),
                 r["ns"]["write"]/1e6,*(t[f]/1e6 for f in ("sync","prepare","intent","put")),
                 (t["ack"]+t["finish"])/1e6)
    print("\n## Largest observed interval at total ranks 29–30 / 总耗时末两位的最大观测区间\n")
    counts = {}
    for method in ("paired","w16"):
        hits = Counter()
        for k,group in current.items():
            if k[1]!="byte":
                for row in sorted(group[method],key=lambda r:r["ns"]["total"])[-2:]:
                    spans = components(row)
                    assert min(spans.values())>=0
                    hits[max(spans,key=spans.get)]+=1
        counts[method] = hits
    line("Interval","Paired","Direct")
    line("---","---","---")
    for k in sorted(set().union(*counts.values())):
        line(k,counts["paired"][k],counts["w16"][k])


if __name__=="__main__":
    report(load("docs/w16/paired.jsonl.gz","paired"), load("docs/w16/direct.jsonl.gz","direct"))
