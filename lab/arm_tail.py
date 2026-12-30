"""Replay the independent EOF-only comparison, never pool with mixed offsets."""
import argparse
from contextlib import redirect_stdout
import gzip
from io import StringIO
from pathlib import Path
import re

from arm_meta import OUT, capture, compare, header, parse, peaks, save, w17


def validate(batches):
    records=(OUT/"tail.sha256").read_text().splitlines()
    pins={name:digest for digest,name in (s.split() for s in records)}
    assert set(pins)=={"base","w17"} and len(records)==len(set(pins.values()))==2
    assert all(re.fullmatch("[a-f0-9]{64}",s) for s in pins.values())
    assert len({b["run"] for b in batches})==len(batches)==2
    for n,b in enumerate(batches,1):
        assert re.fullmatch("rff-[0-9a-f]{16}",b["run"])
        assert (b["trial"],b["route"],b["kind"],b["arch"])==(n,"A",n,"aarch64")
        assert b["base"]==pins["base"] and b["digest"]==pins["w17"]
        with redirect_stdout(StringIO()):
            w17(b,eof=True)


def replay(pack=False):
    if pack:
        batches=[dict(capture("w17","A",n,root=Path("dist/tail")/str(n)),trial=n) for n in (1,2)]
    else:
        with gzip.open(OUT/"tail.jsonl.gz","rt") as src:
            batches=list(map(parse,src))
    validate(batches)
    print("# W17 · EOF 5 MiB · p95 (ms)\n")
    header("Case","Round","N","Wins","Ref","Total","Total Δ %","≤10%","Open Δ %",
           "Ref sync","Sync","Sync Δ %","Ref peak MiB","Peak MiB","Ref CPU ms","CPU ms",
           "CPU Δ %","Ref RX+TX MiB","RX+TX MiB","Net Δ %")
    for group in [[b] for b in batches]+[batches]:
        compare(group,"park","tail")
    peaks(batches,"tail")
    if pack:
        save("tail",batches,OUT)
    return batches


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--pack",action="store_true")
    replay(cli.parse_args().pack)
