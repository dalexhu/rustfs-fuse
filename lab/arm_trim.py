"""Offline replay of pinned ARM64 W16 and W17 stability rounds."""
import argparse
from contextlib import redirect_stdout
import gzip
from io import StringIO
from pathlib import Path
from random import Random
from statistics import median
import re

from arm_lean import early
from arm_replay import capture, header, line, parse, w16, w17

from arm_roles import OUT, save
from arm_stability import tail

LOGS = Path("dist/trim")
ROUTES = [("volume","N1","pool"),("volume","N1","safety")]
TRIALS = [(n,*cell) for n in range(1,4)
          for cell in ROUTES+[("w17","A",1+(n-1)%2)]]


def pins():
    records=(OUT/"clients.sha256").read_text().splitlines()
    result={k:v for v,k in (r.split() for r in records)}
    assert len(records)==4 and set(result)=={"base","w16","w17","confirm"}
    assert len(set(result.values()))==4 and all(re.fullmatch("[a-f0-9]{64}",v) for v in result.values())
    return result


def validate(batches):
    expected=pins()
    *batches,confirmation=batches
    assert (confirmation["trial"],confirmation["route"],confirmation["kind"],confirmation["arch"])==("confirm","A",2,"aarch64")
    assert re.fullmatch("rff-[0-9a-f]{16}",confirmation["run"])
    assert all(b["run"]!=confirmation["run"] for b in batches)
    assert confirmation["base"]==expected["base"] and confirmation["digest"]==expected["confirm"]
    with redirect_stdout(StringIO()):
        w17(confirmation,aligned=True)
    assert len({b["run"] for b in batches})==len(TRIALS)==len(batches)
    for (n,suite,route,kind),b in zip(TRIALS,batches,strict=True):
        assert re.fullmatch("rff-[0-9a-f]{16}",b["run"])
        assert (b["trial"],b["route"],b["kind"],b["arch"])==(n,route,kind,"aarch64")
        assert b["base"]==expected["base"] and b["digest"]==expected["w17" if suite=="w17" else "w16"]
        if suite=="volume":
            assert b["volume"]=="btrfs"
        else:
            assert "volume" not in b
        with redirect_stdout(StringIO()):
            if suite=="w17":
                w17(b,aligned=True)
            elif kind=="safety":
                w16(b)
            else:
                early(b)
                for r in b["samples"]:
                    assert r["trace"]["sync"]>0 and r["trace"]["hash"]>0
                    if r["variant"]=="pool":
                        assert r["trace"]["read"]==0


def positions(batches):
    print("\n## W17 · p50 by dirty block / 按改写位置分组的中位数\n")
    header("Blocks","Mode","N","Calls","CPU ms","RX+TX MiB","Sync ms","Total ms")
    for last in (False,True):
        for name in ("park","aligned"):
            rows=[r for b in batches for r in b["samples"] if r["variant"]==name
                  and r["rep"]>=3 and (r["rep"]%8==7)==last]
            assert len(rows)==(12 if last else 78)
            def cost(*keys):
                return median(sum(node[k] for node in r["nodes"] for k in keys) for r in rows)
            line("7" if last else "0–6",name,len(rows),median(r["requests"] for r in rows),
                 cost("cpu_us")/1000,cost("rx","tx")/(1<<20),
                 median(r["sync_ns"] for r in rows)/1e6,median(r["ns"] for r in rows)/1e6)


def resample(batches):
    # Preserve pairs and the six possible orders within each contiguous block.
    rng=Random(42)
    blocks=[]
    for b in batches:
        rows=[r for r in b["samples"] if r["rep"]>=3]
        blocks.append([[tuple(r["ns"]["sync"] for r in rows[i:i+18] if r["variant"]==m)
                        for m in ("linked","early","pool")] for i in range(0,180,18)])
    changes=[[],[]]
    for _ in range(2000):
        draws=[batch[int(rng.random()*10)] for batch in blocks for _ in range(10)]
        p=[tail([v for block in draws for v in block[i]]) for i in range(3)]
        for i in range(2):
            changes[i].append(100*(p[i+1]/p[0]-1))
    print("\n## W16 · paired block bootstrap / 配对分块重采样\n")
    header("vs linked","Sync p95 Δ % · 2.5%","50%","97.5%")
    for mode,values in zip(("early","pool"),changes,strict=True):
        line(mode,*(sorted(values)[idx] for idx in (49,999,1949)))


def compare(batches,route,method="aligned"):
    multipart = route=="park"
    ref,mode=("park",method) if multipart else ("linked","pool")
    def elapsed(row,phase):
        return row[{"total":"ns","sync":"sync_ns","open":"open_ns"}[phase]] if multipart else row["ns"][phase]
    def group(name):
        return [row for b in batches for row in b["samples"] if row["rep"]>=3 and row["variant"]==name]
    base,trial=group(ref),group(mode)
    def p(rows,key):
        return tail([elapsed(r,key) for r in rows])/1e6
    def change(key):
        return 100*(p(trial,key)/p(base,key)-1)
    wins=sum(elapsed(r,"total")<elapsed(c,"total") for c,r in zip(base,trial,strict=True))
    n=batches[0]["trial"] if len(batches)==1 else "all"
    label=route if not multipart else "W17"
    if multipart:
        def rss(rows):
            return max(r["rss_kib"] for r in rows)/1024
        def cost(rows,*keys):
            return median(sum(node[k] for node in r["nodes"] for k in keys) for r in rows)
        extra=[rss(base),rss(trial)]
        for keys,scale in [(("cpu_us",),1000),(("rx","tx"),1<<20)]:
            a,b=[cost(rows,*keys)/scale for rows in (base,trial)]
            extra.extend([a,b,100*(b/a-1)])
    else:
        extra=[p(group("early"),"sync")]
        for key in ("prepare","put"):
            extra.extend(tail([r["trace"][key] for r in rows])/1e6 for rows in (base,trial))
    line(label,n,len(trial),wins,p(base,"total"),p(trial,"total"),change("total"),
         "pass" if p(trial,"total")<=1.1*p(base,"total") else "miss",
         change("open"),p(base,"sync"),p(trial,"sync"),change("sync"),*extra)


def replay(pack=False):
    def collect(n,s,r,k):
        return dict(capture(s,r,k,root=LOGS/str(n)),trial=n)
    if pack:
        batches=[collect(*trial) for trial in TRIALS]
        batches.append(dict(capture("w17","A",2,root=Path("dist/confirm")),trial="confirm"))
    else:
        with gzip.open(OUT/"fuse.jsonl.gz","rt") as src:
            batches=list(map(parse,src))
    validate(batches)
    print("# Linux ARM64 · p95 (ms)\n")
    labels=("Case","Round","N","Wins","Ref","Total","Total Δ %","≤10%","Open Δ %",
            "Ref sync","Sync","Sync Δ %")
    for route in ("N1","park"):
        if route=="N1":
            print("## W16 · pool vs linked\n")
            header(*labels,"Early sync","Ref prepare","Prepare","Ref PUT","PUT")
        if route=="park":
            print("\n## W17 · aligned vs park\n")
            header(*labels,"Ref peak MiB","Peak MiB","Ref CPU ms","CPU ms","CPU Δ %","Ref RX+TX MiB","RX+TX MiB","Net Δ %")
        selected=[b for b in batches[:-1] if (isinstance(b["kind"],int) if route=="park"
                                         else b["route"]==route and b["kind"]=="pool")]
        assert len(selected)==3
        for batch in selected:
            compare([batch],route)
        compare(selected,route)
        if route=="park":
            compare([batches[-1]],route)
            positions(selected)
        else:
            resample(selected)
    if pack:
        save("fuse",batches)
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
