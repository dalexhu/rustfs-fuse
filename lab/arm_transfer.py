"""Validate both local transport trials without accessing a bucket."""
import argparse
import gzip
import json
from pathlib import Path
import re
from statistics import median

from arm_replay import CASES, capture, header, line, p95, parse, sample, w16, w17

ROOT = Path("docs/arm-transfer")
TRIALS = [("w16",r,"hash") for r in CASES]
TRIALS += [("volume",r,k) for r in CASES for k in ("hash","safety")]
TRIALS += [("w17","A",k) for k in (1,2)]


def put_trial(batch):
    route = batch["route"]
    checks = ["PASS successful PUT backends 1"] if route=="A" else []
    assert batch["checks"] == checks + [f"PASS {route} complete, no remaining mounts",
                                         "PASS cleanup "+batch["run"]]
    rows = iter(batch["samples"])
    assert len(batch["samples"]) == 66*len(CASES[route])
    for op,size,n in CASES[route]:
        groups = {"linked":[], "w16":[]}
        for rep in range(33):
            for method in (groups if (rep+n)%2 else reversed(groups)):
                r = next(rows)
                sample(r,dict(batch,op=op,round=n),size,rep,method,True,"linked",
                       base_digest=batch["base"])
                if rep>=3:
                    groups[method].append(r)
        for method,group in groups.items():
            def tail(rows):
                return p95([r["trace"]["put"] for r in rows])
            def total(rows):
                return p95([r["ns"]["total"] for r in rows])
            slow = sorted(group,key=lambda r:r["trace"]["put"])[28]
            line(batch.get("volume","layer"),route,op,size,"sha256" if method=="w16" else method,
                 tail(group)/1e6,100*(tail(group)/tail(groups["linked"])-1),
                 slow["upstream_ms"][1],total(group)/1e6,
                 100*(total(group)/total(groups["linked"])-1))


def savings(batch):
    groups = {mode:[r for r in batch["samples"] if r["variant"]==mode and r["rep"]>=3]
              for mode in ("bulk","reuse")}
    base,trial = groups.values()

    def delta(metric):
        return 100*(metric(trial)/metric(base)-1)

    def tail(field):
        return delta(lambda rows: p95([r[field] for r in rows]))

    def cost(*fields):
        return delta(lambda rows: median(
            sum(n[k] for n in r["nodes"] for k in fields) for r in rows))

    pairs = list(zip(base,trial,strict=True))
    assert all(a["offset"]==b["offset"] and a["requests"]-b["requests"]==7 for a,b in pairs)
    line(batch["kind"],tail("open_ns"),tail("sync_ns"),tail("ns"),
         sum(b["ns"]<a["ns"] for a,b in pairs),cost("cpu_us"),cost("rx","tx"),
         sum(a["download"]-b["download"] for a,b in pairs)//(1<<20))


def replay(pack=False):
    path = ROOT/"samples.jsonl.gz"
    pins = {k:v for v,k in (s.split() for s in (ROOT/"SHA256SUMS").read_text().splitlines())}
    assert set(pins)=={"base","w16","w17"} and len(set(pins.values()))==3
    assert all(re.fullmatch("[0-9a-f]{64}",d) for d in pins.values())
    if pack:
        runs = [capture(s,r,k,root=Path("dist/transfer"))
                for s,r,k in TRIALS]
    else:
        with gzip.open(path,"rt") as src:
            runs = list(map(parse,src))
    assert [(b["route"],b["kind"]) for b in runs]==[(r,k) for _,r,k in TRIALS]
    assert len({b["run"] for b in runs})==len(TRIALS)
    for (suite,_,_),b in zip(TRIALS,runs,strict=True):
        assert re.fullmatch("rff-[0-9a-f]{16}",b["run"]) and b["arch"]=="aarch64"
        assert b["base"]==pins["base"]
        if suite=="volume":
            assert b["volume"] in ("btrfs","ext2/ext3","ext4","xfs")
        else:
            assert "volume" not in b
        assert b["digest"]==pins["w17" if suite=="w17" else "w16"]
    print("# W16 · PUT p95 (ms)\n")
    header("Stage","Route","Op","Bytes","Mode","PUT","PUT Δ %","Upstream at PUT p95","Total","Total Δ %")
    for b in runs[:-2]:
        (w16 if b["kind"]=="safety" else put_trial)(b)
    print("\n# W17 · p95 (ms)\n")
    header("Round","Mode","Open","Fsync","Total","Fsync vs bulk %","CPU ms","RX MiB","TX MiB",
           "RX+TX MiB","Upload MiB","Peak RSS MiB")
    for b in runs[-2:]:
        w17(b,reuse=True)
    print("\n## Reuse vs bulk / 复用与对照差异\n")
    header("Round","Open Δ %","Fsync Δ %","Total Δ %","Total wins /30","CPU Δ %",
           "RX+TX Δ %","Saved MiB /30")
    for b in runs[-2:]:
        savings(b)
    if pack:
        payload = "".join(json.dumps(b,separators=(",",":"))+"\n" for b in runs)
        with path.open("xb") as out:
            out.write(gzip.compress(payload.encode(),mtime=0))
    return runs


if __name__=="__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
