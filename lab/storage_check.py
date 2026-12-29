"""Replay a diagnostic comparison, never a release gate."""
import gzip
import re
import sys
from pathlib import Path
from statistics import median
from summarize_w16 import parse, sample, p95, require

digest = "951f9554bd7a3b18a9be5018b0aa103857f997e9ad95ba25ad6e6192595939da"
archive = Path("docs/w16/storage.jsonl.gz")
pack = sys.argv[1:] == ["--pack"]
require(pack or not sys.argv[1:], "usage: storage_check.py [--pack]")
lines = []
if pack:
    for route in ("A", "proxy"):
        log = Path(f"dist/storage-{route}.log").read_text().splitlines()
        data = [line for line in log if line.startswith('{"run"')]
        run = parse(data[0])["run"]
        count = "1" if route == "A" else "[234]"
        require("/pkg/w16: OK" in log and log[-4] == "PASS isolated storage comparison"
                and re.fullmatch("PASS successful PUT backends " + count, log[-3])
                and log[-2:] == [f"PASS {route} complete, no remaining mounts", f"PASS cleanup {run}"],
                "missing cleanup or routing evidence")
        lines.extend(data)
else:
    with gzip.open(archive, "rt") as f:
        lines = f.read().splitlines()
require(len(lines) == 330, "sample count")
rows = iter(map(parse, lines))
runs = set()
print("# ARM64 · Docker writable layer (disk) vs tmpfs (ram) · ms\n")
print("|Route|Edit|Bytes|Stage|Total median|Total p95|Open p95|Remote p95|Temp p95|Install p95|Write p95|Draft sync p95|Intent p95|PUT p95|")
print("|---" * 14 + "|")
for route, cases in [("A", [("empty", 1<<20, 2), ("rewrite",4096,1)]), ("proxy",[("byte",4096,1)])]:
    run = None
    for op, size, n in cases + [("short",4096,2)]:
        groups = {"disk": [], "ram": []}
        for rep in range(33):
            for variant in (("disk","ram") if (rep+n)%2 else ("ram","disk")):
                row = next(rows)
                if run is None:
                    run = row["run"]
                    require(re.fullmatch("rff-[a-f0-9]{16}",run) and run not in runs,"bad run")
                    runs.add(run)
                meta = dict(run=run,route=route,round=n,op=op,digest=digest)
                sample(row,meta,size,rep,variant,True,"direct")
                if rep >= 3:
                    groups[variant].append(row)
        for variant, group in groups.items():
            values = [median([r["ns"]["total"] for r in group])]
            for section, keys in [("ns","total open"),("opening","remote temp install"),
                                  ("ns","write"),("trace","sync intent put")]:
                for key in keys.split():
                    values.append(p95([r[section][key] for r in group]) if section in group[0] else None)
            print(f"|{route}|{op}|{size}|{variant}|" + "".join(
                "—|" if v is None else f"{v/1e6:.4f}|" for v in values))
if pack:
    with archive.open("xb") as f:
        f.write(gzip.compress(("\n".join(lines)+"\n").encode(),mtime=0))
