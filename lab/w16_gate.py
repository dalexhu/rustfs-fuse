"""Decide W16 on the ordinary build. The rules were fixed before any data was collected.

Every save is measured three times in rotation: alpha.2, alpha.2 again (the twin) and
the ordinary build. The twin must pass first, otherwise the run proves nothing.
"""
import argparse
import gzip
from itertools import permutations
import json
from math import ceil, exp, log
from pathlib import Path
from random import Random
from statistics import fmean
import sys

from summarize_w16 import ROUTES, SIZES, batches, extract, parse, require, sample

VARIANTS = ("base", "twin", "w16")
WARMUP, SAVES = 6, 120
LIMIT = log(1.10)
ALPHA = .05
SWAPS, DRAWS = 4999, 1000
QUANTILES = {"median": .50, "p95": .95}
MARKERS = (b"RFF_SYNC_TRACE", b"RUSTFS_FUSE_LAB_COPY")
CODES = {"PASS": 0, "FAIL": 2, "INCONCLUSIVE": 3, "INVALID": 4}


def rank(q):
    return ceil(q * SAVES) - 1


def change(old, new, k):
    """Mean over rounds of the log ratio at one rank. Rounds are never pooled."""
    return fmean(log(sorted(b)[k] / sorted(a)[k]) for a, b in zip(old, new, strict=True))


def evidence(old, new, k, rng):
    """One-sided p value for a regression above 10%, swapping labels within each triplet."""
    old = [[x * exp(LIMIT) for x in r] for r in old]
    seen = change(old, new, k)
    if seen <= 0:
        return 1.0
    hits = 1
    for _ in range(SWAPS):
        a, b = [], []
        for x, y in zip(old, new, strict=True):
            bits = rng.getrandbits(SAVES)
            pairs = [(q, p) if bits >> i & 1 else (p, q) for i, (p, q) in enumerate(zip(x, y))]
            a.append([p for p, _ in pairs])
            b.append([q for _, q in pairs])
        hits += change(a, b, k) >= seen - 1e-12
    return hits / (SWAPS + 1)


def resample(old, new, rng):
    """Bootstrap both quantiles together, keeping rounds and triplets intact."""
    out = {name: [0.0] * DRAWS for name in QUANTILES}
    for a, b in zip(old, new, strict=True):
        for d in range(DRAWS):
            pick = rng.choices(range(SAVES), k=SAVES)
            x, y = sorted([a[i] for i in pick]), sorted([b[i] for i in pick])
            for name, q in QUANTILES.items():
                out[name][d] += log(y[rank(q)] / x[rank(q)]) / len(old)
    return out


def upper(draws):
    """One-sided 95% upper bound of the geometric mean over cells."""
    means = sorted(map(fmean, zip(*draws, strict=True)))
    return means[ceil((1 - ALPHA) * DRAWS) - 1]


def judge(cells, variant):
    """cells maps (route, op, size) to {variant: [round 1 totals, round 2 totals]}."""
    tests = len(cells) * len(QUANTILES)
    rows, draws = [], {}
    for key, runs in sorted(cells.items()):
        old, new = runs["base"], runs[variant]
        rng = Random(f"{key} {variant}")
        row = {"key": key}
        for name, q in QUANTILES.items():
            row[name] = change(old, new, rank(q))
            row[name + " p"] = evidence(old, new, rank(q), rng)
        row["regressed"] = min(row[n + " p"] for n in QUANTILES) <= ALPHA / tests
        rows.append(row)
        draws[key] = resample(old, new, rng)
    bounds = {"all routes p95": upper([d["p95"] for d in draws.values()])}
    for route in ROUTES:
        bounds[route + " median"] = upper([d["median"] for k, d in draws.items() if k[0] == route])
    if any(r["regressed"] for r in rows):
        verdict = "FAIL"
    elif max(bounds.values()) <= LIMIT:
        verdict = "PASS"
    else:
        verdict = "INCONCLUSIVE"
    return verdict, rows, bounds


def decide(cells):
    twin, new = judge(cells, "twin"), judge(cells, "w16")
    return ("INVALID" if twin[0] != "PASS" else new[0]), twin, new


def matrix(records):
    cells = {}
    orders = list(permutations(VARIANTS))
    for m in batches(records):
        require(len(m["samples"]) == len(SIZES) * (WARMUP + SAVES) * len(VARIANTS),
                "incomplete sample count")
        rows = iter(m["samples"])
        for size in SIZES:
            totals = {v: [] for v in VARIANTS}
            for rep in range(WARMUP + SAVES):
                for variant in orders[(rep + 3 * m["round"]) % 6]:
                    row = next(rows)
                    require(row["variant"] == variant, "wrong order")
                    old = "base" if variant == "twin" else variant
                    sample(dict(row, variant=old), m, size, rep, old)
                    if rep >= WARMUP:
                        totals[variant].append(row["ns"]["total"])
            cell = cells.setdefault((m["route"], m["op"], size), {v: {} for v in VARIANTS})
            for v in VARIANTS:
                cell[v][m["round"]] = totals[v]
    return {k: {v: [r[1], r[2]] for v, r in c.items()} for k, c in cells.items()}


def percent(x):
    return f"{100 * (exp(x) - 1):+.1f}"


def report(cells):
    verdict, twin, new = decide(cells)
    print("# W16 · Ordinary build / 普通构建\n")
    print(f"**{verdict}** · twin / 同版本对照 {twin[0]} · ordinary / 普通构建 {new[0]}\n")
    print("| 95% upper bound, limit +10% / 上限 | Twin % | Ordinary % |\n|---|---|---|")
    for name in twin[2]:
        print(f"| {name} | {percent(twin[2][name])} | {percent(new[2][name])} |")
    print("\n| Route | Op | B | Twin median % | Twin p95 % | Median % | p | p95 % | p | Note |")
    print("|---" * 10 + "|")
    for a, b in zip(twin[1], new[1], strict=True):
        # Never hide a cell that sits above 10% without enough evidence either way.
        note = ("REGRESSED" if b["regressed"] else
                "over 10%, not proven" if max(b["median"], b["p95"]) > LIMIT else "")
        print("| " + " | ".join(map(str, b["key"])) +
              f" | {percent(a['median'])} | {percent(a['p95'])} | {percent(b['median'])} | "
              f"{b['median p']:.4f} | {percent(b['p95'])} | {b['p95 p']:.4f} | {note} |")
    return verdict


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--run", required=True, help="expected Actions run ID")
    cli.add_argument("--commit", required=True, help="expected test commit")
    cli.add_argument("--pack", type=Path, help="write validated, sanitized trial data to a new file")
    args = cli.parse_args()
    if args.source.is_dir():
        binary = (args.source / "w16-binary" / "w16").read_bytes()
        require(not any(m in binary for m in MARKERS), "not an ordinary build")
        records = list(extract(args.source))
    else:
        with gzip.open(args.source, "rt") as f:
            records = [parse(line) for line in f]
    cells = matrix(records)
    require(records[0]["workflow"] == args.run, "unexpected run")
    require(records[0]["commit"] == args.commit, "unexpected commit")
    if args.pack:
        require(args.source.is_dir(), "--pack requires an artifact directory")
        payload = "".join(json.dumps(m, separators=(",", ":")) + "\n" for m in records)
        with args.pack.open("xb") as out:
            out.write(gzip.compress(payload.encode(), mtime=0))
    verdict = report(cells)
    if verdict != "PASS":
        print(f"W16 ordinary gate: {verdict}", file=sys.stderr)
    return CODES[verdict]


if __name__ == "__main__":
    sys.exit(main())
