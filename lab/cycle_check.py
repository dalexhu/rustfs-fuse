"""Validate the complete operation, recovery evidence and server counters."""
import argparse
from itertools import permutations
import json
from pathlib import Path
import re
from statistics import median

from commit_cost import collect, parse, p95, positive, FIELDS, ROUTES, PART, SIZE
from sparse_cost import line

METHODS = ("base", "put", "dsync")
PHASES = ("open_ns","write_ns","sync_ns","close_ns")
MIB = 1 << 20


def faults(b):
    checks = iter(b["checks"])
    assert next(checks) == "PASS verified full edit cycles"
    assert next(checks) == "PASS compact shifted, tail, disjoint, boundary, resize and clean sync"
    for step in ("copy","upload","complete","abort"):
        for fault in ("reject","lost","kill"):
            row = next(checks).split()
            assert row[:4] == ["PASS","fault",step,fault]
            code = int(row[4])
            if fault=="kill":
                assert code in (5,103,107)
            else:
                assert code == (116 if fault=="reject" or step=="abort" else 5)
            expected = ("aborting" if step=="abort" else "completing" if step=="complete" and fault!="reject"
                        else "parts" if fault=="kill" else "aborted")
            state = "original" if step!="complete" else "external" if fault=="reject" else "draft"
            pending = (step in ("copy","upload") and fault=="kill") or (step=="abort" and fault=="reject")
            assert row[5:] == [expected,state,str(int(pending))]
    if b["route"]!="N1":
        prefix,n = next(checks).rsplit(" ",1)
        assert prefix=="PASS successful PUT backends"
        assert int(n) in ((1,) if b["route"]=="A" else (2,3,4))
    assert list(checks) == [f'PASS {b["route"]} complete, no remaining mounts', "PASS cleanup "+b["run"]]


def samples(b, bulk=False):
    methods = METHODS + (("bulk",) if bulk else ())
    groups = {k:[] for k in methods}
    assert len(b["samples"]) == 33*len(methods)
    for i,s in enumerate(b["samples"]):
        rep,pos = divmod(i,len(methods))
        method = (methods[(rep+2*b["round"]+pos)%4] if bulk else
                  list(permutations(METHODS))[(rep+3*b["round"])%6][pos])
        assert set(s)==FIELDS | set(PHASES) | {"overlap","span","nodes","rss_kib","stage_bytes"}
        assert all(s[k]==b[k] for k in ("run","route","round"))
        assert (s["rep"],s["variant"],s["offset"]) == (rep,method,rep%8*PART+rep*7919+42)
        assert all(positive(s[k]) for k in PHASES)
        assert sum(s[k] for k in PHASES)==s["ns"]<=s["span"]
        assert positive(s["rss_kib"]) and s["stage_bytes"]>=SIZE
        upload = 5*MIB if method in ("dsync","bulk") else SIZE
        assert (s["download"],s["upload"],s["copied"])==(SIZE,upload,SIZE-upload)
        assert s["http"]>SIZE+upload and s["requests"]==(75-56*int(method=="bulk")+int(rep%8!=0) if method in ("dsync","bulk") else 70)
        assert 0<=s["overlap"]<=(1+int(rep%8!=0) if method in ("dsync","bulk") else 0)
        assert len(s["nodes"])==(1 if b["route"]=="N1" else 4)
        for node in s["nodes"]:
            assert set(node)=={"cpu_us","rx","tx","rbytes","wbytes"}
            assert all(type(x) is int and x>=0 for x in node.values())
        assert all(sum(n[k] for n in s["nodes"])>0 for k in ("cpu_us","rx","tx"))
        if rep>=3:
            groups[method].append(s)
    return groups


def report(batches, run, commit, bulk=False):
    candidate = "bulk" if bulk else "dsync"
    assert run.isdecimal() and re.fullmatch("[a-f0-9]{40}",commit)
    assert len(batches)==6
    assert len({b["run"] for b in batches})==6 and len({b["digest"] for b in batches})==1
    cpu,phases = [],[]
    missed = 0
    line("Route","Round","Method","p50 ms","p95 ms","vs α2 %","vs PUT %","D MiB","U MiB",
         "C MiB","Requests avg","Protocol KiB avg","Stage peak MiB","VmHWM MiB")
    line(*["---"]*14)
    for b,(route,num) in zip(batches,[(r,n) for r in ROUTES for n in (1,2)]):
        assert (b["route"],b["round"],b["workflow"],b["commit"],b["attempt"])==(route,num,run,commit,"1")
        assert re.fullmatch("rff-[a-f0-9]{16}",b["run"]) and re.fullmatch("[a-f0-9]{64}",b["digest"])
        faults(b)
        groups = samples(b,bulk)
        tail = {k:p95([r["ns"] for r in rows]) for k,rows in groups.items()}
        missed += 10*tail[candidate] > 11*min(tail["base"],tail["put"])
        for k,rows in groups.items():
            def values(name):
                return [r[name] for r in rows]
            def total(name):
                return median(sum(n[name] for n in r["nodes"]) for r in rows)
            line(route,num,k,median(values("ns"))/1e6,tail[k]/1e6,100*(tail[k]/tail["base"]-1),
                 100*(tail[k]/tail["put"]-1),*(rows[0][f]//MIB for f in ("download","upload","copied")),
                 sum(values("requests"))/30,sum(r["http"]-r["upload"]-r["download"] for r in rows)/30/1024,
                 max(values("stage_bytes"))/MIB,max(values("rss_kib"))/1024)
            cpu.append((route,num,k,total("cpu_us")/1000,*(total(f)/MIB for f in ("rx","tx","rbytes","wbytes"))))
            phases.append((route,num,k,*(stat(values(f))/1e6 for f in PHASES for stat in (median,p95))))
    print(f"\n{missed}/6 over either p95 budget / 任一对照超限\n")
    line("Route","Round","Method","CPU p50 ms","RX p50 MiB","TX p50 MiB","Block read p50 MiB","Block write p50 MiB")
    line(*["---"]*8)
    for row in cpu:
        line(*row)
    print()
    line("Route","Round","Method",*(f"{f} {stat} ms" for f in ("Open","Write","Sync","Close") for stat in ("p50","p95")))
    line(*["---"]*11)
    for row in phases:
        line(*row)
    return missed


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("source",type=Path)
    cli.add_argument("--run",required=True)
    cli.add_argument("--commit",required=True)
    cli.add_argument("--pack",type=Path)
    cli.add_argument("--bulk",action="store_true")
    cli.add_argument("--require-budget",action="store_true")
    args=cli.parse_args()
    batches=list(collect(args.source)) if args.source.is_dir() else [parse(s) for s in args.source.read_text().splitlines()]
    over=report(batches,args.run,args.commit,args.bulk)
    if args.pack:
        assert args.source.is_dir()
        with args.pack.open("x") as out:
            for b in batches:
                print(json.dumps(b,separators=(",",":")),file=out)
    if args.require_budget and over:
        raise SystemExit(2)
