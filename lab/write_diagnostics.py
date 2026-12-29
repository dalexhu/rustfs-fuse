"""Per-cell comparison against a matched control. Never pool raw latencies."""
import argparse
from collections import Counter
import gzip
from statistics import median

from summarize_w16 import evaluate, matrix, parse, p95, MIB
from w17_client_check import check, report
from contextlib import redirect_stdout
from io import StringIO


def journal(path):
    def subtotal(row):
        return sum(row["trace"][name] for name in ("intent", "ack", "finish"))

    with gzip.open(path, "rt") as f:
        cells = matrix([parse(line) for line in f], journal=True)
    print("| Route | Op | Round | B | Control log p95 ms | O_SYNC log p95 ms | Log p50 Δ | Log p95 Δ | fsync p95 Δ | Total p95 Δ |")
    print("|---"*10+"|")
    results = []
    for route, op, rnd, size, pair in cells:
        def compare(field, stat):
            a, b = (stat([field(row) for row in pair[k]]) for k in ("serial", "w16"))
            return 100*(b/a-1)

        log = [p95([subtotal(r) for r in pair[k]])/1e6 for k in ("serial", "w16")]
        deltas = [compare(subtotal, median), compare(subtotal, p95),
                  compare(lambda r: r["ns"]["sync"], p95),
                  compare(lambda r: r["ns"]["total"], p95)]
        results.append((route, log, deltas, evaluate(pair)[2]))
        line = " | ".join(f"{x:+.2f}%" for x in deltas)
        print(f"| {route} | {op} | {rnd} | {size} | {log[0]:.3f} | {log[1]:.3f} | {line} |")
    print("\n| Route | Cells | Control log p95 ms | O_SYNC log p95 ms | Log p50 Δ | Log p95 Δ | fsync p95 Δ | Total p95 Δ | Lower log p95 | Over 10% vs α2 |")
    print("|---"*10+"|")
    for label in ("N1", "A", "proxy", "All"):
        rows = [r for r in results if r[0] == label or label == "All"]
        times = " | ".join(f"{median(c):.3f}" for c in zip(*(r[1] for r in rows)))
        line = " | ".join(f"{median(c):+.2f}%" for c in zip(*(r[2] for r in rows)))
        print(f"| {label} | {len(rows)} | {times} | {line} | "
              f"{sum(r[2][1]<0 for r in rows)} | {sum(not r[3] for r in rows)} |")

    print("\n| Route | Op | Round | B | Serial vs α2 | O_SYNC vs α2 | Open ms | Write ms | Sync ms | Close ms | Log within sync ms |")
    print("|---"*11+"|")
    for route, op, rnd, size, pair in cells:
        base, new, passed = evaluate(pair)
        control = p95([r["ns"]["total"] for r in pair["serial"]])
        if passed and control*10 <= base*11:
            continue
        row = sorted(pair["w16"], key=lambda r: r["ns"]["total"])[28]
        line = " | ".join(f"{row['ns'][k]/1e6:.3f}" for k in ("open", "write", "sync", "close"))
        print(f"| {route} | {op} | {rnd} | {size} | {100*(control/base-1):+.2f}% | "
              f"{100*(new/base-1):+.2f}% | {line} | {subtotal(row)/1e6:.3f} |")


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
    cli.add_argument("kind", choices=("phases", "windows", "journal"))
    cli.add_argument("path")
    cli.add_argument("--feedback", type=int, choices=(1,2), default=1)
    args = cli.parse_args()
    if args.kind == "journal":
        journal(args.path)
    elif args.kind == "phases":
        phases(args.path)
    else:
        windows(args.path, args.feedback)
