"""Offline replay of pinned ARM64 W16 and W17 stability rounds."""
import argparse
from contextlib import redirect_stdout
import gzip
from io import StringIO
from pathlib import Path
from statistics import median
import re

from arm_lean import early
from arm_replay import capture, header, line, parse, w16, w17

from arm_roles import save
from arm_trim import compare, resample
from arm_stability import tail

OUT = Path("docs/arm-meta")
LOGS = Path("dist/meta")
ROUTES = [("volume","N1","pool"),("volume","N1","safety")]
TRIALS = [(n,*cell) for n in range(1,6) for cell in ROUTES]
TRIALS += [(n,"w17","A",1+(n-1)%2) for n in range(1,4)]


def pins(root=OUT):
    records=(root/"clients.sha256").read_text().splitlines()
    result={k:v for v,k in (r.split() for r in records)}
    assert len(records)==3 and set(result)=={"base","w16","w17"}
    assert len(set(result.values()))==3 and all(re.fullmatch("[a-f0-9]{64}",v) for v in result.values())
    return result


def validate(batches,*,trials=TRIALS,expected=None,interior=False):
    expected=expected or pins()
    assert len({b["run"] for b in batches})==len(trials)==len(batches)
    for (n,suite,route,kind),b in zip(trials,batches,strict=True):
        assert re.fullmatch("rff-[0-9a-f]{16}",b["run"])
        assert (b["trial"],b["route"],b["kind"],b["arch"])==(n,route,kind,"aarch64")
        assert b["base"]==expected["base"] and b["digest"]==expected["w17" if suite=="w17" else "w16"]
        if suite=="volume":
            assert b["volume"]=="btrfs"
        else:
            assert "volume" not in b
        with redirect_stdout(StringIO()):
            if suite=="w17":
                w17(b,slots=not interior,interior=interior)
            elif kind=="safety":
                w16(b)
            else:
                early(b)
                for r in b["samples"]:
                    assert r["trace"]["sync"]>0 and r["trace"]["hash"]>0
                    if r["variant"] in ("pool","ahead"):
                        assert r["trace"]["read"]==0


def tail_phases(batches,control="early"):
    print("\n## W16 · phase p95 and same-event costs (ms) / 分阶段及同次保存耗时\n")
    header("Round","Method","Open p95","Remote checks p95","Install p95","Directory sum p95",
           "Open at total p95","Sync at total p95","Prepare at total p95","PUT at total p95")
    for b in batches:
        for method in ("linked",control,"pool"):
            rows=[r for r in b["samples"] if r["rep"]>=3 and r["variant"]==method]
            slow=sorted(rows,key=lambda r:r["ns"]["total"])[56]
            line(b["trial"],method,tail([r["ns"]["open"] for r in rows])/1e6,
                 *(tail([r["opening"][key] for r in rows])/1e6 for key in ("remote","install")),
                 tail([sum(r["dirs"]) for r in rows])/1e6,
                 *(slow["ns"][k]/1e6 for k in ("open","sync")),
                 *(slow["trace"][k]/1e6 for k in ("prepare","put")))


def peaks(batches,candidate="slots"):
    print("\n## W17 · multipart overlap / 分块并发\n")
    header("Mode","N","Peak 1","Peak 2","Peak 3","CPU p95 ms","RX+TX p95 MiB","CPU p50 ms","Total p50 ms")
    for method in ("park",candidate):
        rows=[r for b in batches for r in b["samples"] if r["rep"]>=3 and r["variant"]==method]
        def cost(*keys):
            return [sum(node[k] for node in r["nodes"] for k in keys) for r in rows]
        counts=[sum(r["part_peak"]==i for r in rows) for i in range(1,4)]
        line(method,len(rows),*counts,tail(cost("cpu_us"))/1000,tail(cost("rx","tx"))/(1<<20),
             median(cost("cpu_us"))/1000,median(r["ns"] for r in rows)/1e6)


def paired(batches):
    print("\n## W17 · matched differences, slots minus park / 同位置配对差值\n")
    header("Round","Offset group","N","CPU wins","CPU p50 ms","RX+TX p50 KiB","Sync p50 ms","Total p50 ms")
    for b in batches:
        for middle in (True,False):
            diffs=[]
            for i in range(6,len(b["samples"]),2):
                pair={r["variant"]:r for r in b["samples"][i:i+2]}
                if bool(pair["park"]["rep"]%8)!=middle:
                    continue
                def metrics(r):
                    return (sum(n["cpu_us"] for n in r["nodes"])/1000,
                            sum(n["rx"]+n["tx"] for n in r["nodes"])/1024,
                            r["sync_ns"]/1e6,r["ns"]/1e6)
                diffs.append([a-d for a,d in zip(metrics(pair["slots"]),metrics(pair["park"]),strict=True)])
            assert len(diffs)==(26 if middle else 4)
            line(b["trial"],"3 parts" if middle else "2 parts",len(diffs),
                 sum(r[0]<0 for r in diffs),*map(median,zip(*diffs)))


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
    for route in ("N1","park"):
        if route=="N1":
            print("## W16 · pool vs linked\n")
            header(*labels,"Early sync","Ref prepare","Prepare","Ref PUT","PUT")
        if route=="park":
            print("\n## W17 · slots vs park\n")
            header(*labels,"Ref peak MiB","Peak MiB","Ref CPU ms","CPU ms","CPU Δ %","Ref RX+TX MiB","RX+TX MiB","Net Δ %")
        selected=[b for b in batches if (isinstance(b["kind"],int) if route=="park"
                                         else b["route"]==route and b["kind"]=="pool")]
        assert len(selected)==(3 if route=="park" else 5)
        for batch in selected:
            compare([batch],route,"slots")
        compare(selected,route,"slots")
        if route=="park":
            peaks(selected)
            paired(selected)
        else:
            resample(selected)
            tail_phases(selected)
    if pack:
        save("fuse",batches,OUT)
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
