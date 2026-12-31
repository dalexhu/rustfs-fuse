"""Trace node-local preparation milestones without recording payloads."""
import argparse
from copy import deepcopy
import gzip
from statistics import median

import arm_costs as costs
import arm_xl
from arm_dispatch import OUT, LOGS, header, line, parse, save

LABELS={"part","meta_tmp","meta_object"}


LAYOUT=(("A",1,1),("A",2,1),("B",1,1),("B",2,1),("B",2,8),("A",1,8))


def validate(batches):
    clean=deepcopy(batches)
    for b in clean:
        for row in b["samples"]:
            for node in row["nodes"]:
                creates=node.pop("create")
                assert isinstance(creates,list) and creates==sorted(creates)
                if row["mode"]=="control":
                    assert not creates
                for start,stop,label in creates:
                    assert label in LABELS and type(start) is type(stop) is int
                    assert 0<=start<=stop<=row["ns"]//1000+1000
    arm_xl.validate(clean,LAYOUT)


def stages(node):
    # An O_CREAT event is not required. A peer may expose no matching openat.
    sync={}
    for (a,b,kind),role in zip(node["sync"],node["roles"],strict=True):
        if kind=="fdatasync" and role in LABELS:
            if role in sync:
                return None
            sync[role]=(a,b)
    if set(sync)!=LABELS:
        return None
    sequence=(*sync["part"],*sync["meta_tmp"],*sync["meta_object"])
    if tuple(sorted(sequence))!=sequence:
        return None
    return sequence


def opening(node):
    part=[(a,b) for a,b,role in node["create"] if role=="part"]
    if len(part)==1:
        return part[0]


def windows(rows):
    for row in rows:
        nodes=[stages(node) for node in row["nodes"]]
        if all(nodes):
            yield row,nodes


def report(data):
    print("# RustFS · conditional PUT · ms\n")
    header("Writer","Round","MiB","Control p50","Control p95","Trace p50","Trace p95",
           "Trace Δ p50 %","Control CPU p50","Runqueue p50","Device write ms/op")
    for b,(w,n,mib) in zip(data,LAYOUT,strict=True):
        control,trace=[next(costs.groups([b],mode))[2] for mode in ("control","trace")]
        a,d=([r["ns"]/1e6 for r in g] for g in (control,trace))
        line(w,n,mib,median(a),sorted(a)[28],median(d),sorted(d)[28],100*(median(d)/median(a)-1),
             *(median(costs.total(r,k) for r in control)/1e6 for k in ("runtime","wait")),
             sum(r["vm"]["write_ms"] for r in control)/sum(r["vm"]["writes"] for r in control))
    print("\n## Preparation · p50 ms / 数据准备中位数\n")
    header("Writer","Round","MiB","N","Node","Part open N","Open start","Open duration","Open end → part sync",
           "Part start","Part sync","Part end → tmp sync","Tmp sync","Tmp end → object sync","Object sync")
    for b,(w,n,mib) in zip(data,LAYOUT,strict=True):
        pairs=list(windows(next(costs.groups([b],"trace"))[2]))
        assert len(pairs)>15
        for i in range(4):
            cols=[[nodes[i][0]]+[b-a for a,b in zip(nodes[i],nodes[i][1:])] for _,nodes in pairs]
            opens=[]
            for row,nodes in pairs:
                create=opening(row["nodes"][i])
                if create and create[1]<=nodes[i][0]:
                    a,z=create
                    opens.append((a,z-a,nodes[i][0]-z))
            durations=[median(col)/1000 for col in zip(*opens)] if opens else ["–"]*3
            line(w,n,mib,len(pairs),i+1,len(opens),*durations,*(median(col)/1000 for col in zip(*cols)))
    print("\n## Peers minus receiver · p50 ms / 同请求其他节点中位数减入口节点\n")
    header("Writer","Round","MiB","N","Part start","Part end","Tmp start","Tmp end","Object start",
           "Object end","Receiver part first","Receiver tmp first","Peer part spread","Peers tmp fsync before meta","Receiver tmp fsync before meta")
    for b,(w,n,mib) in zip(data,LAYOUT,strict=True):
        i="AB".index(w)
        pairs=list(windows(next(costs.groups([b],"trace"))[2]))
        gaps=[]
        spreads=[]
        counts=[0,0]
        for row,nodes in pairs:
            peers=nodes[:i]+nodes[i+1:]
            gaps.append([median(vals)-t for vals,t in zip(zip(*peers),nodes[i],strict=True)])
            spreads.append(max(p[0] for p in peers)-min(p[0] for p in peers))
            for j,node in enumerate(row["nodes"]):
                counts[int(j==i)]+=any(role=="tmp" and kind=="fsync" and nodes[j][1]<=a<=z<=nodes[j][2]
                                       for (a,z,kind),role in zip(node["sync"],node["roles"],strict=True))
        line(w,n,mib,len(pairs),*(median(v)/1000 for v in zip(*gaps)),
             *(sum(nodes[i][k]==min(node[k] for node in nodes) for _,nodes in pairs) for k in (0,2)),
             median(spreads)/1000,*counts)


def replay(pack=False):
    if pack:
        data=[costs.capture("volumes",n,(LOGS if size==1 else LOGS/"large")/w) for w,n,size in LAYOUT]
    else:
        with gzip.open(OUT/"prepare.jsonl.gz","rt") as src:
            data=list(map(parse,src))
    validate(data)
    report(data)
    if pack:
        save("prepare",data,OUT)
    return data


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
