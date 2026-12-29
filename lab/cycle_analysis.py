"""Keep matched route/round cost ratios distinct from client latency."""
from pathlib import Path
from statistics import median
from cycle_check import samples, faults, parse, p95, line


def report(batches):
    line("Route","Round","CPU vs α2 %","CPU vs PUT %","RX vs PUT %","TX vs PUT %","Write vs PUT %",
         "Open p95 vs PUT %","Fsync p95 vs PUT %","Total p95 vs PUT %","Total p95 vs α2 %")
    line(*["---"]*11)
    for b in batches:
        groups = samples(b)
        faults(b)
        def compare(field,control="put"):
            def value(rows):
                if field.endswith("ns"):
                    return p95([r[field] for r in rows])
                return median(sum(node[field] for node in r["nodes"]) for r in rows)
            base = value(groups[control])
            return 100*(value(groups["dsync"])/base-1) if base else "—"
        line(b["route"],b["round"],compare("cpu_us","base"),
             *(compare(k) for k in ("cpu_us","rx","tx","wbytes","open_ns","sync_ns","ns")),
             compare("ns","base"))
    print("\n## Phases of the save at total rank 29 / 总耗时第 29 位的各阶段（ms）\n")
    line("Route","Round","Method","Rep","Open","Write","Fsync","Close","Total")
    line(*["---"]*9)
    for b in batches:
        for method, rows in samples(b).items():
            r = sorted(rows, key=lambda row: row["ns"])[28]
            line(b["route"], b["round"], method, r["rep"],
                 *(r[k]/1e6 for k in ("open_ns","write_ns","sync_ns","close_ns","ns")))
    print("\n## Recovery observations / 恢复观测\n")
    line("Stage","Injection","Errno","Journal","Remote","Pending before cleanup","Cases")
    line(*["---"]*7)
    for i in range(1,13):
        fields=[b["checks"][i+1].split()[2:] for b in batches]
        step,fault,_,journal,remote,pending = fields[0]
        line(step,fault,",".join(sorted({r[2] for r in fields})),journal,remote,pending,len(fields))


if __name__=="__main__":
    report([parse(s) for s in Path("docs/w17/cycle.jsonl").read_text().splitlines()])
