"""Offline replay of pinned ARM64 W16 and W17 stability rounds."""
import argparse
from contextlib import redirect_stdout
import gzip
from io import StringIO
import json
from pathlib import Path
import re

from arm_lean import early
from arm_replay import capture, header, line, parse, w16, w17

OUT = Path("docs/arm-stability")
LOGS = Path("dist/stability")
ROUTES = [("volume","N1","guard"),("volume","N1","safety"),
          ("w16","A","guard"),("w16","A","safety")]
TRIALS = [(n,*cell) for n in range(1,4)
          for cell in ROUTES+[("w17","A",1+(n-1)%2)]]


def save(name,batches):
    data="".join(json.dumps(b,separators=(",",":"))+"\n" for b in batches)
    with (OUT/f"{name}.jsonl.gz").open("xb") as out:
        out.write(gzip.compress(data.encode(),mtime=0))


def pins():
    records=(OUT/"clients.sha256").read_text().splitlines()
    result={k:v for v,k in (r.split() for r in records)}
    assert len(records)==3 and set(result)=={"base","w16","w17"}
    assert len(set(result.values()))==3 and all(re.fullmatch("[a-f0-9]{64}",v) for v in result.values())
    return result


def validate(batches):
    expected=pins()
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
                w17(b,park=True)
            elif kind=="safety":
                w16(b)
            else:
                early(b)


def tail(values):
    assert len(values) in (30,60,90,180,300)
    return sorted(values)[(95*len(values)+99)//100-1]


def compare(batches,route):
    random = route=="park"
    ref,mode=("reuse","park") if random else ("linked","early")
    def elapsed(row,phase):
        return row[{"total":"ns","sync":"sync_ns","open":"open_ns"}[phase]] if random else row["ns"][phase]
    def group(name):
        return [row for b in batches for row in b["samples"] if row["rep"]>=3 and row["variant"]==name]
    base,trial=group(ref),group(mode)
    def p(rows,key):
        return tail([elapsed(r,key) for r in rows])/1e6
    def change(key):
        return 100*(p(trial,key)/p(base,key)-1)
    wins=sum(elapsed(r,"total")<elapsed(c,"total") for c,r in zip(base,trial,strict=True))
    n=batches[0]["trial"] if len(batches)==1 else "all"
    label=route if not random else "W17"
    if random:
        def rss(rows):
            return max(r["rss_kib"] for r in rows)/1024
        extra=[rss(base),rss(trial)]
    else:
        slow=sorted(trial,key=lambda r:r["ns"]["total"])[(95*len(trial)+99)//100-1]
        extra=[p(group("w16"),"total"),slow["ns"]["open"]/1e6,
               slow["trace"]["put"]/1e6,slow["upstream_ms"][1],sum(slow["dirs"])/1e6]
    line(label,n,len(trial),wins,p(base,"total"),p(trial,"total"),change("total"),
         "pass" if p(trial,"total")<=1.1*p(base,"total") else "miss",
         change("open"),p(base,"sync"),p(trial,"sync"),change("sync"),*extra)


def replay(pack=False):
    def collect(n,s,r,k):
        return dict(capture(s,r,k,root=LOGS/str(n)),trial=n)
    if pack:
        batches=[collect(*trial) for trial in TRIALS]
    else:
        with gzip.open(OUT/"fuse.jsonl.gz","rt") as src:
            batches=list(map(parse,src))
    validate(batches)
    print("# Linux ARM64 · p95 (ms)\n")
    labels=("Case","Round","N","Wins","Ref","Total","Total Δ %","≤10%","Open Δ %",
            "Ref sync","Sync","Sync Δ %")
    for route in ("N1","A","park"):
        if route=="N1":
            print("## W16 · early vs linked\n")
            header(*labels,"SHA total","Open at p95","PUT at p95","Upstream at p95","Σ dir at p95")
        if route=="park":
            print("\n## W17 · park vs reuse\n")
            header(*labels,"Ref peak MiB","Peak MiB")
        selected=[b for b in batches if (isinstance(b["kind"],int) if route=="park"
                                         else b["route"]==route and b["kind"]=="guard")]
        assert len(selected)==3
        for batch in selected:
            compare([batch],route)
        compare(selected,route)
    if pack:
        save("fuse",batches)
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
