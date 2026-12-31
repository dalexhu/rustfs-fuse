"""Reconstruct the two observed metadata sync waves on four Btrfs nodes."""
import argparse
from collections import Counter
from copy import deepcopy
import gzip
from statistics import median

import arm_costs as costs
from arm_meta import OUT, header, line, parse
from arm_roles import ROLES, events, exposure, save

META={"meta_object","meta_tmp","meta_other"}


def validate(batches,layout=(("A",1,1),("A",2,1),("B",1,1),("B",2,1))):
    assert len(batches)==len({b["run"] for b in batches})==len(layout)
    for idx,b in enumerate(deepcopy(batches)):
        writer,n,mib=layout[idx]
        for row in b["samples"]:
            for node in row["nodes"]:
                labels=node.pop("roles")
                assert isinstance(labels,list) and len(labels)==len(node["sync"])
                assert set(labels)<=(ROLES-{"meta"})|META
                assert (row["mode"]=="trace")==bool(labels)
        costs.validate(b,"volumes",n,writer=writer,mib=mib)


def waves(row):
    # Filter extra sync calls, including unrelated work in the process.
    groups=[]
    for node in row["nodes"]:
        spans=sorted(events(dict(nodes=[node])))
        pair=[e for e in spans if e[2].startswith("meta_")]
        if len(pair)!=2 or len(spans)!=6:
            return None
        rest=[e[2] for e in spans if e not in pair]
        if sorted(rest)!=["object fsync","other fsync","part fdatasync","tmp fsync"]:
            return None
        if any(not e[2].endswith(" fdatasync") for e in pair):
            return None
        groups.append(pair)
    return list(zip(*groups,strict=True))


def metrics(spans):
    starts,ends,_=zip(*spans)
    longest=max(b-a for a,b,_ in spans)
    span=max(ends)-min(starts)
    return [x/1000 for x in (max(starts)-min(starts),longest,span,span-longest,
                               max(ends)-min(ends))]


def report(batches):
    costs.report(batches)
    print("\n## Metadata · all traced windows / 全部跟踪窗口\n")
    header("Round","Path","Calls","Windows","Union p50 ms","Exclusive p50 ms","Exclusive p95 ms")
    for _,n,rows in costs.groups(batches,"trace"):
        for label in sorted(META):
            counts,covered,own=zip(*(exposure(r,label+" fdatasync") for r in rows))
            line(n,label,sum(counts),sum(bool(v) for v in counts),median(covered),median(own),sorted(own)[28])
    print("\n## Per-node order · median ms / 节点内顺序与中位数\n")
    header("Round","Windows","Wave","Tmp","Object","Other","Arrival spread","Longest","Span",
           "Span minus longest","Finish spread","Gap to next wave","Non-overlap count")
    for _,n,rows in costs.groups(batches,"trace"):
        pairs=[p for r in rows if (p:=waves(r))]
        assert len(pairs)>15
        gaps=[min(a for a,_,_ in right)-max(b for _,b,_ in left) for left,right in pairs]
        for i in range(2):
            labels=Counter(k.split()[0] for p in pairs for _,_,k in p[i])
            data=list(zip(*(metrics(p[i]) for p in pairs)))
            line(n,len(pairs),i+1,labels["meta_tmp"],labels["meta_object"],labels["meta_other"],
                 *map(median,data),median(gaps)/1000 if not i else "–",sum(g>=0 for g in gaps) if not i else "–")


    print("\n## Per node · median ms / 节点内时序\n")
    header("Round","Node","N","Tmp start","Tmp duration","Local gap","Object start","Object duration",
           "Tmp first start","Tmp last start","Object last finish")
    for _,n,rows in costs.groups(batches,"trace"):
        pairs=[p for r in rows if (p:=waves(r))]
        for j in range(4):
            local=[]
            for left,right in pairs:
                a,b,_=left[j]
                c,d,_=right[j]
                local.append((a,b-a,c-b,c,d-c))
            line(n,j+1,len(pairs),*(median(col)/1000 for col in zip(*local)),
                 sum(left[j][0]==min(e[0] for e in left) for left,_ in pairs),
                 sum(left[j][0]==max(e[0] for e in left) for left,_ in pairs),
                 sum(right[j][1]==max(e[1] for e in right) for _,right in pairs))


def replay(pack=False):
    if pack:
        batches=[costs.capture("volumes",n,root) for root in ("dist/costs","dist/rotate") for n in (1,2)]
    else:
        with gzip.open(OUT/"xl.jsonl.gz","rt") as src:
            batches=list(map(parse,src))
    validate(batches)
    for i,writer in enumerate("AB"):
        print(f"## Writer {writer} / 入口 {writer}\n")
        report(batches[2*i:2*i+2])
    if pack:
        save("xl",batches,OUT)
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
