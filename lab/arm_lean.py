"""Offline replay of local FUSE and direct RustFS conditional PUT experiments."""
import argparse
import gzip
from itertools import permutations
import json
from pathlib import Path
import re
from statistics import median

from arm_replay import capture, header, line, parse, p95, sample, w16, w17

OUT = Path("docs/arm-lean")
LOGS = Path("dist/lean")
TRIALS = [(s,r,k) for s,r in (("volume","N1"),("w16","A"))
          for k in ("early1","early2","safety")] + [("w17","A",1),("w17","A",2)]
LAYOUTS = ("single","ram","memory","ram4","volumes")


def early(b):
    guard = b["kind"] in ("guard","pool","ahead")
    def tail95(values):
        if guard:
            assert len(values)==60
            return sorted(values)[56]
        return p95(values)
    route = b["route"]
    op,size = ("empty",4096) if route=="N1" else ("byte",1<<20)
    checks = ["PASS successful PUT backends 1"] if route=="A" else []
    assert b["checks"]==checks+[f"PASS {route} complete, no remaining mounts","PASS cleanup "+b["run"]]
    assert len(b["samples"])==(189 if guard else 99)
    candidate="pool" if b["kind"] in ("pool","ahead") else "w16"
    groups = {"linked":[],candidate:[],"ahead" if b["kind"]=="ahead" else "early":[]}
    for i,row in enumerate(b["samples"]):
        rep,pos = divmod(i,3)
        name = list(permutations(groups))[rep%6][pos]
        sample(row,dict(b,op=op,round=2),size,rep,name,True,"linked",base_digest=b["base"])
        if rep>=3:
            groups[name].append(row)
    def tail(rows):
        return tail95([r["ns"]["total"] for r in rows])
    for name,g in groups.items():
        slow = sorted(g,key=lambda r:r["ns"]["total"])[56 if guard else 28]
        line(route,"guard" if guard else b["kind"][-1],"sha256" if name=="w16" else name,
             tail95([r["trace"]["put"] for r in g])/1e6,
             tail95([r["ns"]["sync"] for r in g])/1e6,tail(g)/1e6,
             *(100*(tail(g)/tail(groups[k])-1) for k in ("linked",candidate)),
             slow["ns"]["open"]/1e6,slow["trace"]["put"]/1e6,slow["upstream_ms"][1],
             sum(slow["dirs"])/1e6)


def storage_log(layout,n):
    text=(LOGS/f"{layout}-{n}.log").read_text()
    first,rest=text.split("\n",1)
    label,run=first.split()
    assert label=="lab="+layout
    route="N1" if layout in ("single","ram") else "A"
    if route=="A":
        info,_=json.JSONDecoder().raw_decode(rest)
        drives=4 if layout=="memory" else 1
        assert info["backend"]["onlineDisks"]==4*drives and len(info["servers"])==4
        assert all(x["state"]=="online" and x["drives"]==drives for x in info["servers"])
    lines=rest.splitlines()
    assert lines[-2:]==["PASS verified conditional PUT and stale precondition","PASS cleanup "+run]
    return dict(run=run,route=route,layout=layout,number=n,
                media=[s.split()[1] for s in lines if s.startswith("storage ")],
                samples=[parse(s) for s in lines if s.startswith('{"run"')])


def storage(b,layout,n):
    route="N1" if layout in ("single","ram") else "A"
    assert (b["layout"],b["number"],b["route"])==(layout,n,route)
    count = 1 if route=="N1" else 4
    assert len(b["media"])==count and len(set(b["media"]))==1
    fs=b["media"][0]
    assert fs=="tmpfs" if layout in ("ram","ram4","memory") else fs in ("btrfs","ext2/ext3","ext4","xfs")
    assert len(b["samples"])==66
    groups={"default":[],"sha256":[]}
    for i,r in enumerate(b["samples"]):
        rep,pos=divmod(i,2)
        method=list(groups)[pos if (rep+n)%2 else 1-pos]
        assert (r["run"],r["route"],r["round"],r["rep"],r["variant"])==(b["run"],route,n,rep,method)
        assert r["size"]==(0 if route=="N1" else 1<<20) and 0<r["ns"]<=r["span"]
        assert len(r["nodes"])==count
        for node in r["nodes"]:
            assert set(node)=={"cpu_us","rx","tx","rbytes","wbytes"}
            assert all(type(x) is int and x>=0 for x in node.values())
        if rep>=3:
            groups[method].append(r)
    for method,g in groups.items():
        def total(r,key):
            return sum(node[key] for node in r["nodes"])
        slow=sorted(g,key=lambda r:r["ns"])[28]
        line(layout,n,fs,method,median(r["ns"] for r in g)/1e6,slow["ns"]/1e6,
             max(r["ns"] for r in g)/1e6,total(max(g,key=lambda r:r["ns"]),"cpu_us")/1e3,
             median(total(r,"cpu_us") for r in g)/1e3,total(slow,"cpu_us")/1e3,
             median(total(r,"wbytes") for r in g)/1024,sum(total(r,"wbytes")>0 for r in g),total(slow,"wbytes")/1024)


def replay(pack=False):
    path=OUT/"samples.jsonl.gz"
    pins={name:sha for sha,name in (r.split() for r in (OUT/"SHA256SUMS").read_text().splitlines())}
    assert set(pins)=={"base","w16","w17"} and len(set(pins.values()))==3
    assert all(re.fullmatch("[a-f0-9]{64}",v) for v in pins.values())
    pairs=[(layout,n) for n in (1,2) for layout in LAYOUTS]
    guard_trials=[(s,r,k) for s,r in (("volume","N1"),("w16","A")) for k in ("guard","safety")]
    guard_pin=(OUT/"guard.sha256").read_text().split()
    assert guard_pin[1:]==["w16"] and re.fullmatch("[a-f0-9]{64}",guard_pin[0])
    if pack:
        batches=[capture(s,r,k,root=LOGS) for s,r,k in TRIALS]
        batches.extend(capture(s,r,k,root=Path("dist/guard")) for s,r,k in guard_trials)
        batches.extend(storage_log(layout,n) for layout,n in pairs)
    else:
        with gzip.open(path,"rt") as src:
            batches=list(map(parse,src))
    assert len(batches)==len(TRIALS)+len(guard_trials)+len(pairs)==len({b["run"] for b in batches})
    assert all(re.fullmatch("rff-[a-f0-9]{16}",b["run"]) for b in batches)
    for (suite,r,k),b in zip(TRIALS,batches[:8],strict=True):
        assert (b["route"],b["kind"],b["arch"])==(r,k,"aarch64")
        assert b["base"]==pins["base"] and b["digest"]==pins["w17" if suite=="w17" else "w16"]
        if suite=="volume":
            assert b["volume"] in ("btrfs","ext2/ext3","ext4","xfs")
        else:
            assert "volume" not in b
    print("# W16 · p95 (ms)\n")
    header("Route","Round","Mode","PUT","Fsync","Total","vs linked %","vs sha256 %",
           "Open at total p95","PUT at total p95","Upstream at total p95","Σ dir at total p95")
    for b in batches[:6]:
        (w16 if b["kind"]=="safety" else early)(b)
    for (s,r,k),b in zip(guard_trials,batches[8:12],strict=True):
        assert (b["route"],b["kind"],b["arch"])==(r,k,"aarch64")
        assert b.get("volume")==batches[0].get("volume") if s=="volume" else "volume" not in b
        assert b["digest"]==guard_pin[0] and b["base"]==pins["base"]
        (w16 if k=="safety" else early)(b)
    print("\n# W17 · p95 (ms)\n")
    header("Round","Mode","Open","Fsync","Total","Fsync vs reuse %","CPU ms","RX MiB","TX MiB",
           "RX+TX MiB","Upload MiB","Peak RSS MiB")
    for b in batches[6:8]:
        w17(b,park=True)
    print("\n## Park vs reuse / 暂存复用相对内存副本\n")
    header("Round","Peak RSS Δ %","Open p95 Δ %","Fsync p95 Δ %","Total p95 Δ %","Total wins /30")
    for b in batches[6:8]:
        old,new=([r for r in b["samples"] if r["rep"]>=3 and r["variant"]==mode]
                 for mode in ("reuse","park"))
        def diff(key,stat=p95):
            return 100*(stat([r[key] for r in new])/stat([r[key] for r in old])-1)
        line(b["kind"],diff("rss_kib",max),diff("open_ns"),diff("sync_ns"),diff("ns"),
             sum(t["ns"]<c["ns"] for c,t in zip(old,new,strict=True)))
    print("\n# RustFS · conditional PUT (ms)\n")
    header("Layout","Round","Storage","Checksum","Median","p95","Max","CPU at max","Median CPU","CPU at p95",
           "Median block KiB","Block writes /30","Block KiB at p95")
    for (layout,n),b in zip(pairs,batches[12:],strict=True):
        storage(b,layout,n)
    if pack:
        payload="".join(json.dumps(b,separators=(",",":"))+"\n" for b in batches)
        with path.open("xb") as out:
            out.write(gzip.compress(payload.encode(),mtime=0))
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
