"""Replay matched empty saves and shifted interior 5 MiB writes."""
import argparse
import gzip
from pathlib import Path
from statistics import median
from random import Random

import arm_meta
from arm_replay import capture, header, line, parse
from arm_roles import save
from arm_stability import tail

OUT=Path("docs/arm-dispatch")
LOGS=Path("dist/run")
TRIALS=[(n,"volume","N1",case) for n in range(1,6) for case in ("ahead","safety")]
TRIALS.extend((n,"w17","A",1+(n-1)%2) for n in range(1,4))


def validate(batches):
    arm_meta.validate(batches,trials=TRIALS,expected=arm_meta.pins(OUT),interior=True)


def measured(batches,method):
    return [r for b in batches for r in b["samples"] if r["rep"]>=3 and r["variant"]==method]


def compare(batches):
    label=batches[0]["trial"] if len(batches)==1 else "all"
    for ref in ("linked","pool"):
        a,b=(measured(batches,m) for m in (ref,"ahead"))
        def p95(rows,k):
            return tail([r["ns"][k] for r in rows])/1e6
        cols=[]
        for k in ("open","sync","total"):
            x,y=p95(a,k),p95(b,k)
            cols.extend((x,y,100*(y/x-1)))
        line(label,ref,len(a),sum(r["ns"]["total"]<c["ns"]["total"] for c,r in zip(a,b,strict=True)),
             *cols,"pass" if cols[-1]<=10 else "miss")


def sensitivity(batches):
    # Block bootstrap across complete permutations, independently in each cluster.
    rng=Random(42)
    blocks=[]
    for b in batches:
        rows=[measured([b],m) for m in ("linked","pool","ahead")]
        blocks.append([list(zip(*rows))[i:i+6] for i in range(0,60,6)])
    results=[[],[]]
    for _ in range(2000):
        pairs=[p for cluster in blocks for _ in range(10) for p in cluster[int(rng.random()*10)]]
        q=[tail([r["ns"]["sync"] for r in group]) for group in zip(*pairs)]
        for i in range(2):
            results[i].append(100*(q[2]/q[i]-1))
    header("Ahead sync Δ %","2.5%","50%","97.5%")
    for method,g in zip(("linked","pool"),results):
        line(method,*(sorted(g)[i] for i in (49,999,1949)))


def replay(pack=False):
    if pack:
        data=[dict(capture(s,r,k,root=LOGS/str(n)),trial=n) for n,s,r,k in TRIALS]
    else:
        with gzip.open(OUT/"fuse.jsonl.gz","rt") as src:
            data=list(map(parse,src))
    validate(data)
    print("# W16 · ahead vs linked and pool · p95 ms\n")
    header("Round","Ref","N","Wins","Ref open","Open","Δ %","Ref sync","Sync","Δ %","Ref total","Total","Δ %","Total ≤10%")
    small=data[:10:2]
    for b in small:
        compare([b])
    compare(small)
    print()
    sensitivity(small)
    arm_meta.tail_phases(small,"ahead")
    print("\n## W17 · interior vs park · p95 ms\n")
    header("Case","Round","N","Wins","Ref","Total","Total Δ %","≤10%","Open Δ %",
           "Ref sync","Sync","Sync Δ %","Ref peak MiB","Peak MiB","Ref CPU ms","CPU ms",
           "CPU Δ %","Ref RX+TX MiB","RX+TX MiB","Net Δ %")
    large=data[10:]
    for group in [[b] for b in large]+[large]:
        arm_meta.compare(group,"park","interior")
    arm_meta.peaks(large,"interior")
    print("\n## Matched server costs / 配对服务端开销\n")
    header("Round","CPU wins","CPU p50 Δ ms","RX+TX p50 Δ KiB","Request count p50")
    for b in large:
        a,c=(measured([b],m) for m in ("park","interior"))
        def delta(*keys):
            def cost(r):
                return sum(n[k] for n in r["nodes"] for k in keys)
            return [cost(y)-cost(x) for x,y in zip(a,c,strict=True)]
        cpu=delta("cpu_us")
        line(b["trial"],sum(d<0 for d in cpu),median(cpu)/1000,median(delta("rx","tx"))/1024,
             median(r["requests"] for r in c))
    if pack:
        save("fuse",data,OUT)
    return data


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
