"""Decompose request windows without attributing all VM activity to RustFS."""
import argparse
import gzip
import json
from pathlib import Path
import re
from statistics import median, correlation

from arm_stability import OUT, header, line, parse, save, tail

LAYOUTS=("single","ram","ram4","volumes")
VM=set("writes write_ms busy_ms weighted_ms flushes flush_ms steal iowait ticks".split())
NODE=set("runtime wait slices churn span throttle_us wbytes wios sync".split())


def capture(layout,n,root='dist/costs'):
    text=Path(f"{root}/{layout}-{n}.log").read_text()
    first,rest=text.split("\n",1)
    label,run=first.split()
    assert label=="lab="+layout
    if layout in ("ram4","volumes"):
        info,_=json.JSONDecoder().raw_decode(rest)
        assert info["backend"]["onlineDisks"]==4 and len(info["servers"])==4
        assert all(x["state"]=="online" and x["drives"]==1 for x in info["servers"])
    lines=rest.splitlines()
    assert lines[-2:]==["PASS verified conditional PUT and stale precondition","PASS cleanup "+run]
    return dict(run=run,layout=layout,number=n,
                media=[s.split()[1] for s in lines if s.startswith("storage ")],
                samples=[parse(s) for s in lines if s.startswith('{"run"')])


def intervals(row):
    return sorted(event for node in row["nodes"] for event in node["sync"])


def union(row,kind=None):
    total=end=0
    for a,b,name in intervals(row):
        if kind is not None and kind!=name:
            continue
        total+=max(0,b-max(end,a))
        end=max(end,b)
    return total


def validate(b,layout,n,writer='A',mib=1):
    assert (b["layout"],b["number"])==(layout,n)
    assert re.fullmatch(r"rff-[0-9a-f]{16}",b["run"])
    count=1 if layout in ("single","ram") else 4
    assert b["media"]==["tmpfs" if layout in ("ram","ram4") else "btrfs"]*count
    assert len(b["samples"])==66
    modes=("control","trace") if n==1 else ("trace","control")
    for i,r in enumerate(b["samples"]):
        assert set(r)==set("route run rep mode ns size nodes vm idle idle_ns device round".split())
        assert (r["run"],r["round"],r["mode"],r["rep"])==(b["run"],n,modes[i//33],i%33)
        assert (r["route"],r["size"])==(("N1",0) if count==1 else (writer,mib<<20))
        assert re.fullmatch(r"\d+:\d+",r["device"])
        assert r["ns"]>0 and r["idle_ns"]>0 and len(r["nodes"])==count
        for window in (r["vm"],r["idle"]):
            assert set(window)==VM and all(type(v) is int for v in window.values())
            assert all(v>=0 for k,v in window.items() if k!="iowait")
        for node in r["nodes"]:
            assert set(node)==NODE
            assert all(type(node[k]) is int and node[k]>=0 for k in NODE-{"sync"})
            assert node["span"]>=r["ns"]
            for start,end,kind in node["sync"]:
                assert kind in ("fsync","fdatasync","msync","syncfs")
                assert r["mode"]=="trace" and 0<=start<=end<=r["ns"]//1000+1000
    assert len({r["device"] for r in b["samples"]})==1


def groups(batches,mode):
    for b in batches:
        rows=[r for r in b["samples"] if r["mode"]==mode and r["rep"]>=3]
        assert len(rows)==30
        yield b["layout"],b["number"],rows


def total(r,key):
    return sum(node[key] for node in r["nodes"])


def report(batches):
    print("# RustFS · conditional PUT (ms)\n")
    header("Layout","Round","Control p50","Control p95","Trace p50","Trace p95",
           "Trace Δ p50 %","Sync windows /30","Calls p50","Union p50","Union at trace p95")
    for (layout,n,c),(_,_,g) in zip(groups(batches,"control"),groups(batches,"trace"),strict=True):
        slow=sorted(g,key=lambda r:r["ns"])[28]
        a,d=([r["ns"]/1e6 for r in rows] for rows in (c,g))
        line(layout,n,median(a),tail(a),median(d),tail(d),100*(median(d)/median(a)-1),
             sum(bool(intervals(r)) for r in g),median(len(intervals(r)) for r in g),
             median(union(r) for r in g)/1000,union(slow)/1000)
    print("\n## Trace · union within each PUT / 请求内同步区间并集 (ms)\n")
    header("Layout","Round","fdatasync calls","fsync calls","fdatasync p50","fsync p50",
           "Union p95","Union share p50 %","Sum / union p50")
    for layout,n,g in groups(batches,"trace"):
        def calls(kind):
            return median(sum(e[2]==kind for e in intervals(r)) for r in g)
        def duration(kind):
            return median(union(r,kind) for r in g)/1000
        ratio=[sum(b-a for a,b,_ in intervals(r))/union(r) for r in g if union(r)]
        line(layout,n,calls("fdatasync"),calls("fsync"),duration("fdatasync"),duration("fsync"),
             tail([union(r) for r in g])/1000,median(100000*union(r)/r["ns"] for r in g),
             median(ratio) if ratio else "—")
    print("\n## Control · device and scheduling / 无跟踪的设备与调度窗口\n")
    header("Layout","Round","Span p50 ms","Block KiB p50","Writes /30","Flushes",
           "Device write ms/op","Weighted ms/ms","Quiet ms/ms","CPU p50 ms","Runqueue p50 ms",
           "Runqueue p95 ms","Throttle ms","Steal %","Quiet steal %","Churn")
    for layout,n,g in groups(batches,"control"):
        def vm(k,window="vm"):
            return sum(r[window][k] for r in g)
        def steal(window):
            return 100*vm("steal",window)/vm("ticks",window) if vm("ticks",window) else "—"
        span=[r["nodes"][0]["span"]/1e6 for r in g]
        waits=[total(r,"wait")/1e6 for r in g]
        line(layout,n,median(span),median(total(r,"wbytes") for r in g)/1024,
             sum(total(r,"wios")>0 for r in g),vm("flushes"),
             vm("write_ms")/vm("writes") if vm("writes") else "—",
             vm("weighted_ms")/sum(span),vm("weighted_ms","idle")*1e6/sum(r["idle_ns"] for r in g),
             median(total(r,"runtime") for r in g)/1e6,median(waits),tail(waits),
             sum(total(r,"throttle_us") for r in g)/1000,steal("vm"),steal("idle"),
             sum(total(r,"churn") for r in g))


    print("\n## Control · paired counters / 同窗口关联\n")
    header("Layout","Round","PUT p95 ms","Wait at p95 ms","CPU at p95 ms","Device writes at p95",
           "Weighted ms at p95","Wait r","Device write ms r","Steal ticks","Quiet steal ticks")
    for layout,n,g in groups(batches,"control"):
        slow=sorted(g,key=lambda r:r["ns"])[28]
        def association(metric):
            values=list(map(metric,g))
            return correlation([r["ns"] for r in g],values) if len(set(values))>1 else "—"
        line(layout,n,slow["ns"]/1e6,total(slow,"wait")/1e6,total(slow,"runtime")/1e6,
             slow["vm"]["writes"],slow["vm"]["weighted_ms"],
             association(lambda r:total(r,"wait")),association(lambda r:r["vm"]["write_ms"]),
             sum(r["vm"]["steal"] for r in g),sum(r["idle"]["steal"] for r in g))


def replay(pack=False):
    pairs=[(layout,n) for n in (1,2) for layout in LAYOUTS]
    if pack:
        batches=[capture(*pair) for pair in pairs]
    else:
        with gzip.open(OUT/"costs.jsonl.gz","rt") as src:
            batches=list(map(parse,src))
    assert len({b["run"] for b in batches})==len(pairs)==len(batches)
    for b,pair in zip(batches,pairs,strict=True):
        validate(b,*pair)
    report(batches)
    if pack:
        save("costs",batches)
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
