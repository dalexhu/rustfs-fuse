"""Isolated ARM64 comparisons only. Never mix these data into native gates."""
import argparse
import gzip
import hashlib
from itertools import permutations
import json
from pathlib import Path
import re
from statistics import median

from cycle_check import faults, PHASES, FIELDS
from sparse_cost import line
from summarize_w16 import SAFETY, parse, p95, sample

MIB = 1 << 20
CASES = {"N1":[("empty",MIB,1),("empty",4096,2),("rewrite",4096,1)],
         "A":[("byte",MIB,2),("rewrite",4096,1)]}
METHODS = ("bulk","wide","whole")
if not __debug__:
    raise SystemExit("replay requires assertions")


def digest(name, folder):
    data = (folder/"packages"/name).read_bytes()
    assert data[:6] == b"\x7fELF\x02\x01" and data[18:20]==b"\xb7\x00"
    return hashlib.sha256(data).hexdigest()


def capture(suite, route, kind, *, root=None):
    root = folder = root or Path("dist/cross" if suite=="cross" else "dist/arm")
    if suite=="cross":
        suite="w17"
    if suite=="volume":
        folder/="volume"
        suite="w16"
    if suite=="extended":
        suite="w16"
        text=(folder/f"{kind}.log").read_text()
    else:
        text = (folder/f"{route}-{kind}.log").read_text()
    fs = re.findall(r"^stage volume (ext2/ext3|ext4|xfs|btrfs)$",text,re.M)
    assert len(fs)==int(folder.name=="volume" or kind=="extended-1")
    first, rest = text.split("\n",1)
    layout, run = first.split()
    assert layout == ("lab=single" if route=="N1" else "lab=memory")
    if route=="A":
        info,_ = json.JSONDecoder().raw_decode(rest)
        assert info["backend"]["onlineDisks"]==16 and len(info["servers"])==4
        assert all(n["state"]=="online" and n["drives"]==4 for n in info["servers"])
    lines = rest.splitlines()
    client = "w16" if suite=="w16" else "w17client"
    assert lines.count(f"{client} {route} {run}")==1
    for name in ("base",suite):
        assert lines.count(f"/pkg/{name}: OK")==1
    assert lines.count("rustfs-fuse 0.2.0-alpha.2")==1
    return dict(run=run,route=route,kind=kind,arch="aarch64",base=digest("base",root),
                **({"volume":fs[0]} if fs else {}),
                digest=digest(suite,root),checks=[s for s in lines if s.startswith("PASS ")],
                samples=[parse(s) for s in lines if s.startswith('{"run"')])


def header(*cols):
    line(*cols)
    line(*["---"]*len(cols))


def w16(b):
    route=b["route"]
    checks=SAFETY.copy() if b["kind"]=="safety" else []
    if route=="A":
        checks.append("PASS successful PUT backends 1")
    checks.extend([f"PASS {route} complete, no remaining mounts","PASS cleanup "+b["run"]])
    assert b["checks"]==checks
    if b["kind"]=="safety":
        assert not b["samples"]
        return
    variants=("base","buffered","w16")
    assert len(b["samples"])==len(CASES[route])*99
    rows=iter(b["samples"])
    for op,size,n in CASES[route]:
        groups={k:[] for k in variants}
        for rep in range(33):
            for v in list(permutations(variants))[(rep+3*n)%6]:
                r=next(rows)
                sample(r,dict(b,op=op,round=n),size,rep,v,True,"linked",base_digest=b["base"])
                if rep>=3:
                    groups[v].append(r)
        def total(method):
            return p95([x["ns"]["total"] for x in groups[method]])
        for name,g in groups.items():
            extra=["—"]*5
            if name!="base":
                first=[s["first"][0] if op=="byte" else s["opening"]["temp"] for s in g]
                extra=[p95(first)/1e6,*(p95(list(a))/1e6 for a in zip(*(s["dirs"] for s in g))),
                       p95([s["trace"]["put"] for s in g])/1e6]
            line(route,op,n,size,"linked" if name=="w16" else name,*extra,
                 p95([s["ns"]["open"] for s in g])/1e6,
                 p95([s["ns"]["sync"] for s in g])/1e6,total(name)/1e6,
                 *(100*(total(name)/total(ref)-1) for ref in variants[:2]))


def w17(b, cross=False, *, reuse=False, park=False, aligned=False, slots=False, eof=False, interior=False):
    faults(b)
    methods = ("bulk","parallel","read16","wide") if cross else METHODS
    if interior:
        methods=("park","interior")
    elif eof:
        methods=("park","tail")
    elif slots:
        methods=("park","slots")
    elif aligned:
        methods = ("park","aligned")
    elif park:
        methods = ("reuse","park")
    elif reuse:
        methods = ("bulk","reuse")
    groups={m:[] for m in methods}
    assert len(b["samples"])==33*len(methods)
    for i,r in enumerate(b["samples"]):
        rep,pos=divmod(i,len(methods))
        if reuse or park or aligned or slots or eof or interior:
            method = methods[pos if (rep+b["kind"])%2 else 1-pos]
        elif cross:
            method=methods[(rep+2*b["kind"]+(0,1,3,2)[pos])%4]
        else:
            method=list(permutations(METHODS))[(rep+3*b["kind"])%6][pos]
        assert set(r)==FIELDS|set(PHASES)|{"overlap","span","nodes","rss_kib","stage_bytes"}|({"part_peak","bounds"} if interior else {"part_peak"} if slots or eof else set())
        if slots or eof:
            limit=2 if method in ("slots","tail") or (not eof and rep%8==0) else 3
            assert type(r["part_peak"]) is int and 1<=r["part_peak"]<=limit
            assert r["overlap"]<=r["part_peak"]
        assert (r["run"],r["route"],r["round"],r["rep"],r["variant"])==(b["run"],"A",b["kind"],rep,method)
        if interior:
            from interior import location
            pos=location(rep)
            assert r["offset"]==pos and 1<=pos//(8*MIB)<=6 and pos%(8*MIB)>=5*MIB
            end=(pos//MIB+1)*MIB if method=="interior" else pos+1
            assert r["bounds"]==[[0,end-5*MIB],[end,64*MIB]]
            assert end-5*MIB<=pos<end and r["overlap"]<=r["part_peak"]<=3
        else:
            assert r["offset"]==(59*MIB+(rep*162731)%(5*MIB) if eof else rep%8*8*MIB+rep*7919+42)
        assert all(type(r[k]) is int and r[k]>0 for k in PHASES)
        assert sum(r[k] for k in PHASES)==r["ns"]<=r["span"]
        assert r["rss_kib"]>0 and r["stage_bytes"]>=64*MIB
        upload=64 if method=="whole" else 8 if method=="aligned" else 5
        hit = method in ("reuse","park","aligned","slots","tail","interior") and rep>0
        download = 0 if hit else 64*MIB
        assert (r["download"],r["upload"],r["copied"])==(download,upload*MIB,(64-upload)*MIB)
        assert r["http"]>download+upload*MIB
        calls = 19 if method in ("bulk","parallel","reuse","park","aligned","slots","tail","interior") else 15
        if hit:
            calls -= 7  # One GET 304 replaces eight GET 206 responses.
            assert r["http"] < (upload+1)*MIB
        if method=="aligned" and rep%8==7:
            calls-=1
        extra=1 if interior else int(method=="park" if eof else rep%8!=0)
        assert r["requests"]==(10 if method=="whole" else calls+extra)
        assert 0<=r["overlap"]<=(0 if method=="whole" else 1+extra)
        assert len(r["nodes"])==4
        for node in r["nodes"]:
            assert set(node)=={"cpu_us","rx","tx","rbytes","wbytes"}
            assert all(type(x) is int and x>=0 for x in node.values())
        assert all(sum(node[k] for node in r["nodes"])>0 for k in ("cpu_us","rx","tx"))
        if rep>=3:
            groups[method].append(r)
    for m,g in groups.items():
        def cost(*keys):
            return median(sum(node[k] for node in r["nodes"] for k in keys) for r in g)
        def tail(field,rows):
            return p95([r[field] for r in rows])
        line(b["kind"],m,*(tail(f,g)/1e6 for f in ("open_ns","sync_ns","ns")),
             100*(tail("sync_ns",g)/tail("sync_ns",groups[methods[0]])-1),
             cost("cpu_us")/1000,cost("rx")/MIB,cost("tx")/MIB,cost("rx","tx")/MIB,
             g[0]["upload"]//MIB,max(r["rss_kib"] for r in g)/1024)


def extended(b):
    variants=("base","buffered","w16")
    assert b["checks"]==["PASS N1 complete, no remaining mounts","PASS cleanup "+b["run"]]
    assert len(b["samples"])==369
    rows=iter(b["samples"])
    groups={k:[] for k in variants}
    for rep in range(123):
        for v in list(permutations(variants))[rep%6]:
            r=next(rows)
            sample(r,dict(b,op="empty",round=2),4096,rep,v,True,"linked",base_digest=b["base"])
            if rep>=3:
                groups[v].append(r)
    for block in range(5):
        selection=slice(30*(block-1),30*block) if block else slice(None)
        rank=28 if block else 113
        ordered={k:sorted(g[selection],key=lambda r:r["ns"]["total"]) for k,g in groups.items()}
        for mode,g in ordered.items():
            r=g[rank]
            total=r["ns"]["total"]
            t=r.get("trace")
            line(b.get("volume","layer"),block or "all","linked" if mode=="w16" else mode,
                 median(s["ns"]["total"] for s in g)/1e6,total/1e6,
                 100*(total/ordered["base"][rank]["ns"]["total"]-1),
                 r["ns"]["open"]/1e6,t["put"]/1e6 if t else "—",r["upstream_ms"][1],
                 sum(r["dirs"])/1e6 if t else "—")


def replay(suite, pack, *, archive=None, expected=None):
    mode=suite
    if mode in ("volume","extended"):
        suite="w16"
    pairs=([(route,k) for route in CASES for k in ("local","safety")] if suite=="w16"
           else [("A",1),("A",2)])
    path=Path(f"docs/{suite}/volume.jsonl.gz" if mode=="volume" else f"docs/{suite}/arm.jsonl.gz")
    if mode=="extended":
        pairs=[("N1","extended-0"),("N1","extended-1")]
        path=Path("docs/w16/extended.jsonl.gz")
    if archive is not None:
        path=archive
    if pack:
        batches=[capture(mode,*pair) for pair in pairs]
    else:
        with gzip.open(path,"rt") as src:
            batches=list(map(parse,src))
    assert [(b["route"],b["kind"]) for b in batches]==pairs
    assert len({b["run"] for b in batches})==len(pairs)
    assert len({(b["base"],b["digest"]) for b in batches})==1
    if expected is not None:
        assert all((b["base"],b["digest"])==expected for b in batches), "unexpected ARM64 binaries"
    heading = "###" if archive is not None else "#"
    print(f'{heading} Linux ARM64 · {suite.upper()}\n\nalpha.2 build `{batches[0]["base"]}`\n')
    print(f'Lab build `{batches[0]["digest"]}`\n')
    if mode=="extended":
        assert "volume" not in batches[0] and batches[1]["volume"] in ("ext2/ext3","ext4","xfs","btrfs")
    elif mode=="volume":
        assert len({b["volume"] for b in batches})==1
        assert batches[0]["volume"] in ("ext2/ext3","ext4","xfs","btrfs")
        print("Docker volume · "+batches[0]["volume"]+"\n")
    else:
        assert all("volume" not in b for b in batches)
    if mode=="extended":
        header("Stage","Block","Mode","Median","p95","vs α2 %","Open at p95","PUT at p95",
               "Upstream at p95","Σ dir at p95")
    elif suite=="w16":
        header("Route","Op","Cell","Bytes","Mode","Editing temp","Editing dir","Sending dir",
               "Retire dir","PUT","Open","Sync","Total","vs α2 %","vs buffered %")
    else:
        header("Round","Mode","Open","Fsync","Total","Fsync vs bulk %","CPU ms","RX MiB","TX MiB",
               "RX+TX MiB","Upload MiB","Peak RSS MiB")
    for b in batches:
        assert b["arch"]=="aarch64" and re.fullmatch(r"rff-[0-9a-f]{16}", b["run"])
        assert all(re.fullmatch("[0-9a-f]{64}",b[k]) for k in ("digest","base"))
        if suite=="w16":
            (extended if mode=="extended" else w16)(b)
        else:
            w17(b, mode=="cross")
    if pack:
        raw="".join(json.dumps(b,separators=(",",":"))+"\n" for b in batches)
        with path.open("xb") as out:
            out.write(gzip.compress(raw.encode(),mtime=0))
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("suite",choices=("w16","w17","volume","extended"))
    cli.add_argument("--pack",action="store_true")
    args=cli.parse_args()
    replay(args.suite,args.pack)
