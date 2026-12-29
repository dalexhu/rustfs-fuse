"""Track exact prior budget misses and flag new misses across the full matrix."""
import argparse
import gzip
from statistics import median

from summarize_w16 import evaluate, matrix, parse, p95, require


def load(path, mode):
    with gzip.open(path, "rt") as f:
        return {tuple(key):group for *key,group in matrix([parse(l) for l in f],journal=mode)}


def change(a,b):
    return 100*(b/a-1)


def compare(previous,current,retire=False,data=False,paired=False,direct=False,barrier=False,buffered=False):
    control = "eager" if retire else "serial"
    interval = ("ack","finish") if retire else ("prepare","intent")
    label = "Ack + finish" if retire else "Prepare + intent"
    if data or paired or direct or barrier or buffered:
        control = "barrier" if buffered else "direct" if barrier else "paired" if direct else "data" if paired else "retire"
        interval, label = ("sync",), "Draft sync"
    by_route = retire or data or paired or direct or barrier or buffered
    require(previous.keys() == current.keys(), "different test cells")
    print(f"|Route|Op|Round|Bytes|Old vs α2 %|New vs α2 %|{control.title()} vs α2 %|Open Δ %|{label} Δ %|Sync Δ %|Total Δ %|Status|")
    print("|---"*12+"|")
    counts = dict(clear=0, persistent=0, new=0, pass_both=0)
    groups = {}
    for key, pair in current.items():
        old, prior, was_ok = evaluate(previous[key])
        base, candidate, ok = evaluate(pair)
        name = ("pass_both" if ok else "new") if was_ok else ("clear" if ok else "persistent")
        counts[name] += 1
        def times(variant):
            rows = pair[variant]
            def phase(k):
                return p95([r["ns"][k] for r in rows])
            # Add adjacent stages per save before taking the percentile.
            pre = p95([sum(r["trace"][k] for k in interval) for r in rows])
            return phase("open"), pre, phase("sync"), phase("total")
        ctrl = times(control)
        delta = [change(a,b) for a,b in zip(ctrl,times("w16"))]
        groups.setdefault(key[0] if by_route else key[1],[]).append(delta)
        if name != "pass_both":
            cols = [change(old,prior),change(base,candidate),change(base,ctrl[-1]),*delta]
            print("|"+"|".join(map(str,key))+"|"+"|".join(f"{x:+.2f}" for x in cols)+f"|{name}|")
    print("\n"+" · ".join(f"{k} {v}" for k,v in counts.items()))
    print(f"\n|{'Route' if by_route else 'Op'}|Cells|Open Δ %|{label} Δ %|Sync Δ %|Total Δ %|")
    print("|---"*6+"|")
    for op,rows in [*groups.items(),("All",sum(groups.values(),[]))]:
        print(f"|{op}|{len(rows)}|"+"|".join(f"{median(c):+.2f}" for c in zip(*rows))+"|")
    return counts


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("previous")
    cli.add_argument("current")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--small", action="store_true")
    mode.add_argument("--retire", action="store_true")
    mode.add_argument("--data", action="store_true")
    mode.add_argument("--paired",action="store_true")
    args = cli.parse_args()
    previous = load(args.previous, "data" if args.paired else "retire" if args.data else "eager" if args.retire else True)
    if args.small:
        previous = {k:v for k,v in previous.items() if k[-1] <= 1 << 20}
    mode = "paired" if args.paired else "data" if args.data else "retire" if args.retire else "eager" if args.small else "pipeline"
    compare(previous, load(args.current, mode), args.retire, args.data, args.paired)
