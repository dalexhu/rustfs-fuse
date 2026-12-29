"""Validate paired W16 and published alpha.2 results before comparing latency."""
import argparse
from itertools import permutations
import gzip
import hashlib
import json
from pathlib import Path
import re
from statistics import median
import sys

from w15_cases import DIGEST, LIMIT, MIB

ROUTES = ("N1", "A", "proxy")
OPS = ("empty", "short", "rewrite", "byte")
SIZES = (4096, MIB, LIMIT)
VARIANTS = ("base", "w16")
PHASES = ("open", "write", "sync", "close", "total")
SAFETY = [
    "PASS HEAD succeeds but object GET denied",
    "PASS existing descriptor and zero-byte commit",
    "PASS conflict and draft deleted 116",
    "PASS conflict and draft replaced 116",
    "PASS conflict and draft quota 28",
    "PASS conflict and draft meta 95",
    "PASS killed mount before sync, original retained, offline export",
]
RUSTFS = "2b7ab5b97481d4670de29826b09999ec809ad94e1825cec39642023477742620"
AMD64 = "731e5da6197ab36a70be97a3fc094e9b56958c2f6ec2c1386189c5817f28b249"


def require(test, reason):
    if not test:
        raise ValueError(reason)


def unique(items):
    out = dict(items)
    require(len(out) == len(items), "duplicate JSON field")
    return out


def parse(line):
    return json.loads(line, object_pairs_hook=unique)


def header(path, binary):
    lines = path.read_text().splitlines()
    workflow, attempt, commit, digest = lines[-1].split()
    require(digest == binary, "wrong W16 executable")
    kernel, = [s.split()[1] for s in lines if s.startswith("Linux ") and s.endswith(" x86_64")]
    require(any(s.startswith("runner=github-hosted arch=X64 ") for s in lines) and
            f"daemon=x86_64 kernel={kernel}" in lines and
            f"docker.io/rustfs/rustfs@sha256:{RUSTFS}" in lines and
            f"sha256:{AMD64}" in lines, "invalid runner or RustFS image")
    return dict(workflow=workflow, attempt=attempt, commit=commit, digest=digest,
                kernel=kernel, image=AMD64)


def scan(path, route, op, number):
    """Strip topology addresses and collect only bounded evidence fields."""
    first, data = path.read_text().split("\n", 1)
    run = first.split()[1]
    layout = "single" if route == "N1" else "memory"
    require(first == f"lab={layout} {run}", "wrong lab")
    if layout == "memory":
        cluster, end = json.JSONDecoder(object_pairs_hook=unique).raw_decode(data)
        backend, nodes = cluster["backend"], cluster["servers"]
        require(backend["backendType"] == "Erasure" and backend["onlineDisks"] == 16
                and backend["offlineDisks"] == 0 and backend["totalSets"] == [1]
                and backend["totalDrivesPerSet"] == [16] and backend["standardSCParity"] == 4
                and sorted(n["endpoint"] for n in nodes) == [f"node{i}:9000" for i in range(1, 5)]
                and all(n["state"] == "online" and n["drives"] == 4 for n in nodes),
                "wrong D1 topology")
        data = data[end:].lstrip("\n")
    rows = data.splitlines()
    require(rows[:5] == [f"w16 {route} {run}",
                         "rustfs-fuse-v0.2.0-alpha.2-linux-x86_64.tar.gz: OK",
                         "rustfs-fuse-v0.1.0-linux-x86_64.tar.gz: OK",
                         "rustfs-fuse 0.2.0-alpha.2", "/pkg/w16: OK"], "failed package checks")
    require(rows[-2:] == [f"PASS {route} complete, no remaining mounts", f"PASS cleanup {run}"],
            "missing cleanup")
    payload = rows[5:-2]
    backends = None
    if route != "N1":
        line = payload.pop()
        require(re.fullmatch("PASS successful PUT backends [1-4]", line), "missing PUT backends")
        backends = int(line.split()[-1])
    if op != "safety":
        payload = [parse(s) for s in payload]
    return dict(route=route, op=op, round=number, run=run, backends=backends,
                cleanup=True, samples=payload)


def extract(root):
    binary = (root / "w16-binary" / "w16").read_bytes()
    require(binary[:6] == b"\x7fELF\x02\x01" and binary[18:20] == b"\x3e\x00",
            "expected Linux x86_64 W16 binary")
    digest = hashlib.sha256(binary).hexdigest()
    jobs = [(r, op) for r in ROUTES for op in (*OPS, "safety")]
    expected = {f"{r}-{op}" for r, op in jobs} | {"w16-binary"}
    require({p.name for p in root.iterdir()} == expected, "wrong artifact set")
    for route, op in jobs:
        folder = root / f"{route}-{op}"
        require(sorted(p.name for p in folder.iterdir()) == ["1.log", "2.log", "host.txt"],
                "incomplete job")
        env = header(folder / "host.txt", digest)
        for n in (1, 2):
            yield env | scan(folder / f"{n}.log", route, op, n)


TRACE = "sync read hash guards prepare intent put ack finish".split()


def sample(row, meta, size, rep, variant, phases=False, journal=False):
    fields = "run route round variant digest op size rep roles ns rss_kib stage_bytes verified logical"
    if journal in ("barrier","buffered"):
        fields += " upstream_ms"
        h,r = row["upstream_ms"]
        require(all(type(x) is int for x in (h,r)) and 0<=h<=r, "invalid PUT upstream")
    if phases and variant != "base":
        fields += " trace"
        if journal:
            fields += " policy"
            mode = journal if isinstance(journal, str) else "journal"
            require(row.get("policy") == (variant if variant in ("serial","eager","retire","data","paired","direct","barrier") else mode),
                    "unexpected journal mode")
        if journal in ("barrier","buffered"):
            fields += " dirs"
            a,b,c = row["dirs"]
            require(all(type(x) is int and x>0 for x in (a,b,c)) and
                    b<=row["trace"]["intent"] and c<=row["trace"]["finish"], "invalid directory barriers")
            if meta["op"]=="byte":
                fields += " first"
                w,i = row["first"]
                require(type(w) is int and type(i) is int and w>0 and a<=i
                        and w+i<=row["ns"]["write"], "invalid first write")
            else:
                require(a<=row["opening"]["install"], "invalid open directory sync")
        if journal in ("direct","barrier","buffered") and meta["op"] != "byte":
            fields += " opening"
            o = row["opening"]
            require(set(o) == {"remote","temp","overlap","install"} and
                    all(type(x) is int and x > 0 for x in o.values()) and
                    max(o["remote"],o["temp"]) <= o["overlap"] and
                    o["overlap"]+o["install"] <= row["ns"]["open"], "invalid open phases")
        t = row["trace"]
        require(set(t) == set(TRACE) and all(type(x) is int and x >= 0 for x in t.values()),
                "invalid sync trace")
        local = t["sync"] + t["read"] + t["hash"]
        lower = (local + t["guards"] if variant == "serial" or (journal not in ("pipeline","eager","retire","data","paired","direct","barrier","buffered") and (journal or row["verified"] > MIB))
                 else max(local, t["guards"]))
        require(t["prepare"] >= lower and min(t["put"], t["guards"], t["intent"], t["ack"], t["finish"]) > 0
                and sum(t[k] for k in TRACE[4:]) <= row["ns"]["sync"], "inconsistent phase timings")
    require(set(row) == set(fields.split()), "unexpected sample fields")
    op = meta["op"]
    require(all(row[k] == meta[k] for k in ("run", "route", "round", "op")) and
            (row["variant"], row["size"], row["rep"]) == (variant, size, rep)
            and row["digest"] == (DIGEST if variant == "base" else meta["digest"]),
            "wrong pair, order or binary")
    logical = {"empty": 0, "short": 4096, "rewrite": size, "byte": 1}[op]
    length = size if op == "byte" else logical
    for k in ("size", "round", "rep", "verified", "logical", "stage_bytes", "rss_kib"):
        require(type(row[k]) is int and row[k] >= 0, "invalid integer")
    require(row["rss_kib"] > 0 and row["logical"] == logical and row["verified"] == length,
            "invalid write or verification")
    times = row["ns"]
    require(set(times) == set(PHASES) and all(type(ns) is int and ns > 0 for ns in times.values())
            and 2 * times["total"] == sum(times.values()), "invalid phase times")
    skip = variant != "base" and op != "byte"
    calls = {"HEAD200": 2, "GET200": 2, "PUT200": 1}
    calls.update({"GET304": 1} if skip else {"GET206": (size + MIB - 1) // MIB})
    require(set(row["roles"]) == {"target", "bucket"}, "unexpected key role")
    for role, expected in (("target", calls), ("bucket", {"GET200": 1})):
        counts = row["roles"][role]
        require(set(counts) == {"download", "upload", "http", "calls"} and
                counts["calls"] == expected and all(type(n) is int for n in counts["calls"].values()),
                "unexpected requests")
        require(all(type(counts[k]) is int for k in ("download", "upload", "http")) and
                counts["download"] == (size if role == "target" and not skip else 0) and
                counts["upload"] == (length if role == "target" else 0) and
                counts["http"] > counts["download"] + counts["upload"], "unexpected bytes")


def batches(records):
    """Yield each timed batch after checking the complete set, its identity and safety."""
    pending = {(r, op, n) for r in ROUTES for op in (*OPS, "safety") for n in (1, 2)}
    runs, identities, kernels = set(), set(), {}
    for m in records:
        fields = "route op round run backends cleanup samples workflow attempt commit digest kernel image"
        require(set(m) == set(fields.split()), "unexpected evidence fields")
        route, op, number = m["route"], m["op"], m["round"]
        key = route, op, number
        require(type(number) is int and key in pending, "wrong or duplicate round")
        pending.remove(key)
        require(re.fullmatch("rff-[0-9a-f]{16}", m["run"]) and m["run"] not in runs, "mixed run IDs")
        runs.add(m["run"])
        require(all(re.fullmatch(r"[1-9][0-9]*", m[k]) for k in ("workflow", "attempt"))
                and re.fullmatch("[0-9a-f]{40}", m["commit"]) and re.fullmatch("[0-9a-f]{64}", m["digest"])
                and m["image"] == AMD64 and re.fullmatch("[a-zA-Z0-9_.+-]+", m["kernel"])
                and kernels.setdefault((route, op), m["kernel"]) == m["kernel"], "wrong environment")
        identities.add(tuple(m[k] for k in ("workflow", "attempt", "commit", "digest")))
        require(m["cleanup"] is True and m["backends"] in {
            "N1": (None,), "A": (1,), "proxy": (2, 3, 4)}[route], "wrong backend or cleanup")
        if op == "safety":
            require(m["samples"] == SAFETY, "incomplete safety checks")
            continue
        yield m
    require(not pending and len(identities) == 1, "incomplete matrix or mixed builds")


def matrix(records, phases=False, journal=False):
    sizes = SIZES[:2] if journal in ("eager","retire","data","paired","direct","barrier","buffered") else SIZES
    phases = phases or journal
    variants = ("base", {"buffered":"barrier","barrier":"direct","direct":"paired","paired":"data","data":"retire","retire":"eager"}.get(journal,"serial"), "w16") if phases else VARIANTS
    cells = []
    for m in batches(records):
        route, op, number = m["route"], m["op"], m["round"]
        require(len(m["samples"]) == len(sizes)*33*len(variants), "incomplete sample count")
        rows = iter(m["samples"])
        for size in sizes:
            measured = {v: [] for v in variants}
            for rep in range(33):
                order = (list(permutations(variants))[(rep+3*number) % 6] if phases else
                         VARIANTS if (rep + number) % 2 else reversed(VARIANTS))
                for variant in order:
                    row = next(rows)
                    sample(row, m, size, rep, variant, phases, journal)
                    if rep >= 3:
                        measured[variant].append(row)
            cells.append((route, op, number, size, measured))
    return sorted(cells)


def p95(values):
    """The nearest-rank p95 is order statistic 29 in each 30-sample cell."""
    require(len(values) == 30, "incorrect measured sample count")
    return sorted(values)[28]


def evaluate(measured):
    base, new = (p95([s["ns"]["total"] for s in measured[v]]) for v in VARIANTS)
    return base, new, new * 10 <= base * 11


def table(cells):
    print("# W16 · Paired measurements / 配对测量")
    print("\n| Route | Op | Round | B | Base p95 ms | W16 p95 ms | Change % | ≤ 10% |")
    print("|---" * 8 + "|")
    failures = 0
    for route, op, number, size, measured in cells:
        base, new, passed = evaluate(measured)
        failures += int(not passed)
        verdict = "PASS" if passed else "FAIL"
        print(f"| {route} | {op} | {number} | {size} | {base/1e6:.6f} | {new/1e6:.6f} | "
              f"{100*(new/base - 1):+.2f} | {verdict} |")
    print(f"\n{failures} / {len(cells)} over budget / 超出预算")
    print("\n| Route | Op | Round | B | Variant | L | D | U | U/L | (D+U)/L | Req | HTTP B | Stage B max | "
          "RSS KiB max | Open ms | p95 | Write ms | p95 | Sync ms | p95 | Close ms | p95 | Total ms | p95 |")
    print("|---" * 24 + "|")
    for route, op, number, size, measured in cells:
        for variant in measured:
            rows = measured[variant]
            roles = rows[0]["roles"]
            length = rows[0]["logical"]
            down, up = roles["target"]["download"], roles["target"]["upload"]
            requests = sum(sum(role["calls"].values()) for role in roles.values())
            http = median(sum(role["http"] for role in r["roles"].values()) for r in rows)
            cells_out = [route, op, number, size, variant, length, down, up,
                         up / length if length else "-", (up+down)/length if length else "-",
                         requests, http, max(r["stage_bytes"] for r in rows), max(r["rss_kib"] for r in rows)]
            for phase in PHASES:
                times = [r["ns"][phase] for r in rows]
                cells_out.extend([f"{median(times)/1e6:.6f}", f"{p95(times)/1e6:.6f}"])
            print("| " + " | ".join(map(str, cells_out)) + " |")
    if len(cells[0][-1]) == 3:
        print("\n## fsync p95 (ms) / 同步分阶段 p95（毫秒）\n")
        print("| Route | Op | Round | B | Variant | " + " | ".join(TRACE) + " | fsync |")
        print("|---" * (6+len(TRACE)) + "|")
        for route, op, number, size, measured in cells:
            for variant in (v for v in measured if v != "base"):
                rows = measured[variant]
                values = [p95([r["trace"][k] for r in rows]) for k in TRACE]
                values.append(p95([r["ns"]["sync"] for r in rows]))
                print(f"| {route} | {op} | {number} | {size} | {variant} | " +
                      " | ".join(f"{v/1e6:.4f}" for v in values) + " |")
    return failures


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--run", help="expected Actions run ID")
    cli.add_argument("--commit", help="expected test commit")
    cli.add_argument("--pack", type=Path, help="write validated, sanitized trial data to a new file")
    cli.add_argument("--report-only", action="store_true", help="report p95 violations without exit 2")
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--phases", action="store_true")
    modes.add_argument("--journal", action="store_true")
    modes.add_argument("--pipeline", action="store_true")
    modes.add_argument("--small", action="store_true")
    modes.add_argument("--buffered", action="store_true")
    modes.add_argument("--barrier", action="store_true")
    modes.add_argument("--direct", action="store_true")
    modes.add_argument("--paired", action="store_true")
    modes.add_argument("--data", action="store_true")
    modes.add_argument("--retire", action="store_true")
    args = cli.parse_args()
    if args.source.is_dir():
        records = list(extract(args.source))
    else:
        with gzip.open(args.source, "rt") as f:
            records = [parse(line) for line in f]
    cells = matrix(records, args.phases, "buffered" if args.buffered else "barrier" if args.barrier else "direct" if args.direct else "paired" if args.paired else "data" if args.data else "retire" if args.retire else "eager" if args.small else "pipeline" if args.pipeline else args.journal)
    require(not args.run or records[0]["workflow"] == args.run, "unexpected run")
    require(not args.commit or records[0]["commit"] == args.commit, "unexpected commit")
    if args.pack:
        require(args.source.is_dir(), "--pack requires an artifact directory")
        payload = "".join(json.dumps(m, separators=(",", ":")) + "\n" for m in records)
        with args.pack.open("xb") as out:
            out.write(gzip.compress(payload.encode(), mtime=0))
    if table(cells) and not args.report_only:
        print("W16 blocked by the p95 gate", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
