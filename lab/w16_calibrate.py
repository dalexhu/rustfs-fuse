"""How often does the ordinary gate err? Replay it on alpha.2 noise from past native runs.

Neighbouring alpha.2 saves of one run stand in for two identical builds. Each trial draws
two past runs per cell, resamples their pairs to full size and injects a known change.
"""
import argparse
from collections import Counter
import gzip
import json
from multiprocessing import Pool
from pathlib import Path
from random import Random

import w16_gate
from w16_gate import SAVES, judge

DOCS = Path(__file__).resolve().parents[1] / "docs/w16"
RUNS = "raw phases guards journal pipeline small retire data paired direct barrier buffered".split()
SCENARIOS = {
    "identical builds": lambda key, hit, rng: 1,
    "20% faster everywhere": lambda key, hit, rng: .8,
    "10% slower everywhere": lambda key, hit, rng: 1.1,
    "25% slower in one cell": lambda key, hit, rng: 1.25 if key == hit else 1,
    "10% of saves doubled on route A": lambda key, hit, rng: 2 if key[0] == "A" and rng.random() < .1 else 1,
    "10% of saves tripled in one cell": lambda key, hit, rng: 3 if key == hit and rng.random() < .1 else 1,
}


def history():
    pairs = {}
    for name in RUNS:
        with gzip.open(DOCS / f"{name}.jsonl.gz", "rt") as f:
            for m in map(json.loads, f):
                if m["op"] == "safety":
                    continue
                saves = {}
                for s in m["samples"]:
                    if s["variant"] == "base" and s["rep"] >= 3:
                        saves.setdefault(s["size"], []).append(s["ns"]["total"])
                for size, t in saves.items():
                    pairs.setdefault((m["route"], m["op"], size), []).append(list(zip(t[::2], t[1::2], strict=True)))
    return pairs


def trial(job):
    name, seed = job
    rng = Random(f"{name} {seed}")
    pairs = history()
    hit = rng.choice(sorted(pairs))
    cells = {}
    for key, runs in sorted(pairs.items()):
        cell = cells[key] = {"base": [], "w16": []}
        for run in rng.sample(runs, 2):
            drawn = [p if rng.random() < .5 else p[::-1] for p in rng.choices(run, k=SAVES)]
            cell["base"].append([a for a, _ in drawn])
            cell["w16"].append([b * SCENARIOS[name](key, hit, rng) for _, b in drawn])
    w16_gate.DRAWS = 200
    return name, judge(cells, "w16")[0]


def old_rule(trials):
    """Cells over +10% when the former gate, 30 saves per round, compares identical builds."""
    pairs, rng, counts = history(), Random("old rule"), []
    for _ in range(trials):
        over = 0
        for runs in pairs.values():
            for run in rng.sample(runs, 2):
                drawn = [p if rng.random() < .5 else p[::-1] for p in rng.choices(run, k=30)]
                a, b = (sorted(side)[28] for side in zip(*drawn, strict=True))
                over += 10 * b > 11 * a
        counts.append(over)
    return sum(counts) / trials, counts.count(0)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--trials", type=int, default=60)
    cli.add_argument("--jobs", type=int, default=8)
    args = cli.parse_args()
    mean, clean = old_rule(1000)
    print(f"Former gate on identical builds: {mean:.1f} of 72 cells over, {clean} of 1000 trials pass\n")
    with Pool(args.jobs) as pool:
        seen = Counter(pool.imap_unordered(trial, [(n, i) for n in SCENARIOS for i in range(args.trials)]))
    print(f"| Injected change, {args.trials} trials | PASS | FAIL | INCONCLUSIVE |\n|---|---|---|---|")
    for name in SCENARIOS:
        print(f"| {name} | " + " | ".join(str(seen[name, v]) for v in ("PASS", "FAIL", "INCONCLUSIVE")) + " |")
