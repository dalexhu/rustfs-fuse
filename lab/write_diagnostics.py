"""Per-cell comparison against a matched control. Never pool raw latencies."""
import argparse
from collections import Counter
import gzip
from statistics import median

from summarize_w16 import evaluate, matrix, parse, p95, MIB
from w17_client_check import check, report
from contextlib import redirect_stdout
from io import StringIO


def phases(path):
    with gzip.open(path, "rt") as f:
        cells = matrix([parse(line) for line in f], phases=True)
    print("| Route | Op | Round | B | Overlap | Prepare p95 Δ | fsync p95 Δ | Total p95 Δ | p95 vs PUT α2 | Slowest two fsyncs · largest stages |")
    print("|---"*10+"|")
    stats = []
    tails = {}
    typical = []
    for route, op, rnd, size, data in cells:
        def change(field, name, stat=p95):
            a, b = (stat([r[field][name] for r in data[k]]) for k in ("serial", "w16"))
            return 100*(b/a-1)

        def largest(row):
            times = {k: row["trace"][k] for k in ("prepare", "intent", "put", "ack", "finish")}
            times["other"] = row["ns"]["sync"] - sum(times.values())
            return max(times, key=times.get)

        eligible = data["w16"][0]["verified"] <= MIB
        slow = sorted(data["w16"], key=lambda r: r["ns"]["sync"])[-2:]
        major = [largest(row) for row in slow]
        key = (route, "≤1 MiB" if eligible else "64 MiB")
        tails.setdefault(key, Counter()).update(major)
        base, new, passed = evaluate(data)
        prep = change("trace", "prepare")
        sync = change("ns", "sync")
        total = change("ns", "total")
        if eligible:
            typical.append((change("trace", "prepare", median), change("ns", "sync", median),
                            change("ns", "total", median)))
        stats.append((eligible, prep, sync, total, passed, major))
        print(f"| {route} | {op} | {rnd} | {size} | {'yes' if eligible else 'no'} | {prep:+.2f}% | "
              f"{sync:+.2f}% | {total:+.2f}% | {100*(new/base-1):+.2f}% | {', '.join(major)} |")

    print("\n| Overlap | Cells | Median prepare Δ | Median fsync Δ | Median total Δ | Over 10% vs α2 | Largest stages · counts |")
    print("|---"*7+"|")
    for use in (True, False):
        rows = [r for r in stats if r[0] == use]
        deltas = " | ".join(f"{median(r[i] for r in rows):+.2f}%" for i in (1, 2, 3))
        counts = Counter(k for r in rows for k in r[-1])
        names = ", ".join(f"{k} {counts[k]}" for k in sorted(counts))
        print(f"| {'yes' if use else 'no'} | {len(rows)} | {deltas} | {sum(not r[4] for r in rows)} | {names} |")


    print("\n| Eligible | Median p50 change | Lower p50 |")
    print("|---|---|---|")
    for name, values in zip(("prepare", "fsync", "total"), zip(*typical)):
        print(f"| {name} | {median(values):+.2f}% | {sum(x<0 for x in values)}/{len(values)} |")
    print()
    fields = ("prepare", "intent", "put", "ack", "finish", "other")
    print("\n| Route | Output | Tails | " + " | ".join(fields) + " |")
    print("|---" * (3+len(fields)) + "|")
    for (route, size), counts in sorted(tails.items()):
        values = " | ".join(str(counts[k]) for k in fields)
        print(f"| {route} | {size} | {sum(counts.values())} | {values} |")


def windows(path, feedback):
    with open(path) as f:
        batches = [parse(line) for line in f]
    with redirect_stdout(StringIO()):
        report(batches, adaptive=True, feedback=feedback)
    print("| Route | Round | Saves | Increased | Reduced | Admitted >4 | Peak active | Peak copies | Limit 1 in first four |")
    print("|---"*9+"|")
    for batch in batches:
        rows = check(batch, adaptive=True, feedback=feedback)["adaptive"]
        windows = [[4]+[event[2] for event in r["window"]] for r in rows]
        up = sum(any(b>a for a,b in zip(w,w[1:])) for w in windows)
        down = sum(any(b<a for a,b in zip(w,w[1:])) for w in windows)
        peak = [max(e[3] for e in r["window"]) for r in rows]
        collapsed = sum(1 in w[1:5] for w in windows)
        copies = max(r["overlap"] for r in rows)
        print(f"| {batch['route']} | {batch['round']} | {len(rows)} | {up} | {down} | "
              f"{sum(n>4 for n in peak)} | {max(peak)} | {copies} | {collapsed} |")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kind", choices=("phases", "windows"))
    cli.add_argument("path")
    cli.add_argument("--feedback", type=int, choices=(1,2), default=1)
    args = cli.parse_args()
    if args.kind == "phases":
        phases(args.path)
    else:
        windows(args.path, args.feedback)
