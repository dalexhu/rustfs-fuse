"""Recompute the FUSE W17 experiment and reject incomplete or mixed artifacts."""
import argparse
from itertools import permutations
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median

if not __debug__:
    raise SystemExit("W17 requires assertions")

ROUTES = ("N1", "A", "proxy")
PART = 8 << 20
SIZE = 8 * PART
FIELDS = set("run route round rep variant offset ns sync_ns upload copied download requests http".split())
CHECKS = [
    "PASS repeated commits, clean sync, short tail, crossing, resize fallback",
    "PASS conflict journal and draft",
    "PASS lost journal and draft",
]


def unique(items):
    data = dict(items)
    assert len(data) == len(items), "duplicate JSON field"
    return data


def parse(line):
    return json.loads(line, object_pairs_hook=unique)


def collect(root):
    binary = sha256((root / "w17-binary/w17").read_bytes()).hexdigest()
    for route in ROUTES:
        folder = root / route
        assert sorted(p.name for p in folder.iterdir()) == ["1.log", "2.log", "host.txt"]
        host = (folder / "host.txt").read_text().splitlines()
        assert any(s.startswith("runner=github-hosted arch=X64 ") for s in host)
        kernel, = [s.split()[1] for s in host if s.startswith("Linux ") and s.endswith(" x86_64")]
        workflow, attempt, commit, digest = host[-1].split()
        assert digest == binary
        for number in (1, 2):
            log = (folder / f"{number}.log").read_text().splitlines()
            run = log[0].split()[1]
            layout = "single" if route == "N1" else "memory"
            assert log[0] == f"lab={layout} {run}"
            assert log.count(f"w17client {route} {run}") == 1
            assert log.count("/pkg/w17: OK") == 1
            assert log.count("rustfs-fuse-v0.2.0-alpha.2-linux-x86_64.tar.gz: OK") == 1
            assert log[-2:] == [f"PASS {route} complete, no remaining mounts", f"PASS cleanup {run}"]
            if route != "N1":
                info, _ = json.JSONDecoder().raw_decode("\n".join(log[1:]))
                assert info["backend"]["onlineDisks"] == 16 and len(info["servers"]) == 4
                assert all(n["state"] == "online" and n["drives"] == 4 for n in info["servers"])
            yield dict(route=route, run=run, round=number, workflow=workflow, attempt=attempt,
                       digest=digest, commit=commit, kernel=kernel,
                       checks=[s for s in log if s.startswith("PASS ")],
                       samples=[parse(s) for s in log if s.startswith('{"run"')])


def verify_window(row):
    # Replay the admission decisions from the completion order. The
    # workload has one dirty part, so the four-upload buffer cap never binds.
    active = set()
    feedback_from = 0
    limit, next_part, best = 4, 0, 2**64
    assert len(row["window"]) == 8
    for event in row["window"]:
        assert len(event) == 4 and all(type(x) is int for x in event)
        while len(active) < limit and next_part < 8:
            active.add(next_part)
            next_part += 1
        part, us, after, pending = event
        assert part in active and pending == len(active)
        active.remove(part)
        assert 0 <= us <= row["sync_ns"]//1000
        if part != row["offset"]//PART and part >= feedback_from:
            best = min(best, us)
            if us > 120000 or us > 2*best:
                if row.get("feedback") == 2 and limit > 1:
                    feedback_from = next_part
                limit = max(1, limit//2)
            elif us <= 80000 and 2*us <= 3*best:
                limit = min(6, limit+1)
        assert limit == after
    assert not active and next_part == 8


def check(batch, parallel=False, adaptive=False, feedback=1):
    assert set(batch) == set("route run round workflow attempt digest commit kernel checks samples".split())
    route, number, run = batch["route"], batch["round"], batch["run"]
    assert route in ROUTES and number in (1, 2)
    assert re.fullmatch("rff-[0-9a-f]{16}", run)
    assert re.fullmatch("[0-9a-f]{64}", batch["digest"]) and re.fullmatch("[0-9a-f]{40}", batch["commit"])
    assert batch["workflow"].isdigit() and batch["attempt"].isdigit()
    assert re.fullmatch("[A-Za-z0-9._+-]+", batch["kernel"])
    ends = [f"PASS {route} complete, no remaining mounts", f"PASS cleanup {run}"]
    backends = {"N1": [0], "A": [1], "proxy": [2, 3, 4]}[route]
    assert batch["checks"] in [CHECKS + ([f"PASS successful PUT backends {n}"] if n else []) + ends
                               for n in backends]
    variants = ("base", "copy", "parallel") if parallel else ("base", "copy")
    if adaptive:
        parallel = True
        variants = ("base", "parallel", "adaptive")
    assert len(batch["samples"]) == 33 * len(variants)
    rows = iter(batch["samples"])
    times = {k: [] for k in variants}
    for rep in range(33):
        if parallel:
            order = list(permutations(variants))[(rep + 3*number) % 6]
        else:
            order = variants if (rep + number) % 2 else variants[::-1]
        for variant in order:
            row = next(rows)
            expected = FIELDS | {"overlap"} if parallel else FIELDS
            if variant == "adaptive":
                expected = expected | {"window"}
                if feedback == 2:
                    expected = expected | {"feedback"}
                    assert type(row.get("feedback")) is int and row["feedback"] == 2
            assert set(row) == expected
            if parallel:
                assert type(row["overlap"]) is int
                assert 0 <= row["overlap"] <= {"base": 0, "copy": 1, "parallel": 4, "adaptive": 6}[variant]
            assert (row["run"], row["route"], row["round"], row["rep"], row["variant"]) == (
                run, route, number, rep, variant)
            assert all(type(row[k]) is int for k in FIELDS - {"run", "variant", "route"})
            assert row["offset"] == (rep % 8)*PART + (42 + rep*7919) % PART
            upload = SIZE if variant == "base" else PART
            assert (row["download"], row["upload"], row["copied"]) == (SIZE, upload, SIZE-upload)
            assert row["requests"] == (70 if variant == "base" else 81)
            assert row["http"] > SIZE + upload and 0 < row["sync_ns"] < row["ns"]
            if variant == "adaptive":
                verify_window(row)
            if rep >= 3:
                times[variant].append(row)
    if parallel:
        assert max(r["overlap"] for r in times["parallel"]) >= 2, "no overlapping copy observed"
    if adaptive:
        assert max(r["overlap"] for r in times["adaptive"]) >= 2, "adaptive copies never overlapped"
    return times


def report(records, parallel=False, adaptive=False, feedback=1):
    parallel = parallel or adaptive
    pending = {(r, i) for r in ROUTES for i in (1, 2)}
    runs, sources, hosts = set(), set(), {}
    output, failures = [], []
    for batch in records:
        data = check(batch, parallel, adaptive, feedback)
        route, number = batch["route"], batch["round"]
        pending.remove((route, number))
        assert batch["run"] not in runs
        runs.add(batch["run"])
        sources.add(tuple(batch[k] for k in ("workflow", "attempt", "commit", "digest")))
        assert hosts.setdefault(route, batch["kernel"]) == batch["kernel"]
        row = [route, str(number), batch["run"]]
        for name in data:
            for metric in ("sync_ns", "ns"):
                values = sorted(s[metric] for s in data[name])
                row.extend([f"{median(values)/1e6:.2f}", f"{values[28]/1e6:.2f}"])
            if name == "base":
                baseline = values[28]
            if name == ("parallel" if adaptive else "copy"):
                serial = values[28]
        if parallel:
            row.extend([str(max(r["overlap"] for r in data[name])),
                        f"{(values[28]/serial-1)*100:+.2f}%"])
        change = (values[28] / baseline - 1) * 100
        if values[28]*10 > baseline*11:
            failures.append((route, number))
        row.append(f"{change:+.2f}%")
        output.append("| " + " | ".join(row) + " |")
    assert not pending and len(sources) == 1
    extra = " Parallel fsync ms | p95 | Parallel total ms | p95 | Peak copies | vs serial |" if parallel else ""
    if adaptive:
        extra = " Adaptive fsync ms | p95 | Adaptive total ms | p95 | Peak copies | vs fixed |"
    control = "Fixed" if adaptive else "Copy"
    print(f"| Route | Round | Run | PUT fsync ms | p95 | PUT total ms | p95 | {control} fsync ms | p95 | {control} total ms | p95 |" + extra + " Total p95 change |")
    print("|---" * (18 if parallel else 12) + "|")
    print(*output, sep="\n")
    return failures


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--pack", type=Path)
    cli.add_argument("--run")
    cli.add_argument("--commit")
    cli.add_argument("--report-only", action="store_true", help="report p95 misses without changing correctness gates")
    cli.add_argument("--parallel", action="store_true", help="require three-way comparison and overlapping copies")
    cli.add_argument("--adaptive", action="store_true")
    cli.add_argument("--feedback", type=int, choices=(1, 2), default=1)
    opts = cli.parse_args()
    if opts.feedback == 2 and not opts.adaptive:
        cli.error("--feedback 2 requires --adaptive")
    if opts.source.is_dir():
        records = list(collect(opts.source))
    else:
        records = [parse(s) for s in opts.source.read_text().splitlines()]
    failures = report(records, opts.parallel, opts.adaptive, opts.feedback)
    assert not opts.run or records[0]["workflow"] == opts.run
    assert not opts.commit or records[0]["commit"] == opts.commit
    if opts.pack:
        assert opts.source.is_dir()
        with opts.pack.open("x") as f:
            for row in records:
                print(json.dumps(row, separators=(",", ":")), file=f)
    if failures and not opts.report_only:
        raise SystemExit("W17 FUSE p95 regression over 10% " + str(failures))
