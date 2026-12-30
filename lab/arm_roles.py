"""Compare labeled server barriers within conditional PUT windows."""
import argparse
from copy import deepcopy
import gzip
import json
from pathlib import Path
from statistics import median

import arm_costs as costs
from arm_stability import line, header, parse, tail

OUT=Path("docs/arm-trim")
PAIRS=[(k,n) for n in (1,2) for k in ("single","volumes")]
ROLES={"part","tmp","meta","object","other","unknown"}


def save(name,batches,output=OUT):
    data="".join(json.dumps(b,separators=(",",":"))+"\n" for b in batches)
    with (output/f"{name}.jsonl.gz").open("xb") as out:
        out.write(gzip.compress(data.encode(),mtime=0))


def validate(batches):
    assert len({b["run"] for b in batches})==len(PAIRS)==len(batches)
    for b,pair in zip(deepcopy(batches),PAIRS,strict=True):
        for row in b["samples"]:
            for node in row["nodes"]:
                roles=node.pop("roles")
                assert isinstance(roles,list) and len(roles)==len(node["sync"])
                assert set(roles)<=ROLES
                assert (row["mode"]=="trace")==bool(roles)
        costs.validate(b,*pair)


def events(row):
    return [(a,b,role+" "+kind) for node in row["nodes"]
            for (a,b,kind),role in zip(node["sync"],node["roles"],strict=True)]


def exposure(row,label):
    spans=events(row)
    def union(spans):
        return costs.union(dict(nodes=[dict(sync=spans)]))
    own=[e for e in spans if e[2]==label]
    rest=[e for e in spans if e[2]!=label]
    # Descriptive only. No assertion that a barrier can be elided.
    return len(own),union(own)/1000,(union(spans)-union(rest))/1000


def replay(pack=False):
    if pack:
        batches=[costs.capture(*pair) for pair in PAIRS]
    else:
        with gzip.open(OUT/"roles.jsonl.gz","rt") as src:
            batches=list(map(parse,src))
    validate(batches)
    costs.report(batches)
    print("\n## Sync roles · ms / 同步对象分组\n")
    header("Layout","Round","Role","Present /30","Calls p50","Union p50","Exclusive p50","Exclusive p95","Exclusive at traced PUT p95")
    for layout,n,rows in costs.groups(batches,"trace"):
        slow=sorted(rows,key=lambda r:r["ns"])[28]
        for label in sorted({e[2] for row in rows for e in events(row)}):
            counts,covered,unique=zip(*(exposure(r,label) for r in rows))
            line(layout,n,label,sum(bool(v) for v in counts),median(counts),median(covered),
                 median(unique),tail(unique),exposure(slow,label)[2])
    print("\n## Modal sync pattern only · p50 ms / 仅保留最常见同步组合\n")
    header("Layout","Round","N","Meta exclusive","Before first","Between syncs","After last","Object ends last")
    for layout,n,rows in costs.groups(batches,"trace"):
        expected=["meta fdatasync","object fsync"]
        expected+=["other fsync","tmp fdatasync"] if layout=="single" else [
            "part fdatasync","tmp fsync","meta fdatasync","other fsync"]
        selected=[r for r in rows if all(sorted(e[2] for e in events(dict(nodes=[node])))==sorted(expected)
                                        for node in r["nodes"])]
        assert len(selected)>len(rows)//2
        def summary(r):
            spans=events(r)
            first=min(a for a,_,_ in spans)
            last=max(b for _,b,_ in spans)
            return (exposure(r,"meta fdatasync")[2],first/1000,(last-first-costs.union(r))/1000,
                    r["ns"]/1e6-last/1000,any(b==last and k=="object fsync" for _,b,k in spans))
        *columns,last=zip(*(summary(r) for r in selected))
        line(layout,n,len(selected),*map(median,columns),sum(last))
    if pack:
        save("roles",batches)
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
