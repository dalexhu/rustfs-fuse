"""Replay the RustFS width sweep and compact FUSE replacements."""
import argparse
from itertools import permutations
import json
from pathlib import Path
import re
from statistics import median
from commit_cost import counters, collect, parse, p95, positive, ROUTES, FIELDS

MIB = 1 << 20
STAGES = ("multipart_set_disk_encode", "multipart_set_disk_rename_part",
          "multipart_set_disk_integrity_write", "multipart_copy_admission_wait",
          "multipart_set_disk_writer_setup", "multipart_set_disk_commit_lock")
WIDTHS = (0, 1, 2, 4, 8, -1)
METHODS = ("put", "parallel", "compact")


def part_count(rep):
    # 5 MiB of client data followed and preceded by balanced ranges <= 24 MiB.
    prefix = rep % 8 * 8
    return 1 + (prefix+23)//24 + (59-prefix+23)//24


def sweep(b):
    samples = b["samples"]
    assert len(samples) == 33*len(WIDTHS)
    assert b["checks"] == ["PASS cleanup " + b["run"]]
    nodes = 1 if b["route"] == "N1" else 4
    order = WIDTHS if b["round"] == 1 else reversed(WIDTHS)
    for index, mode in enumerate(order):
        group = samples[33*index:33*(index+1)]
        op = "compact" if mode == -1 else "copy" if mode else "put"
        width = 4 if mode == -1 else mode
        expected = 0
        for rep, s in enumerate(group):
            fields = set("run route rep op width ns nodes span round".split())
            assert (s["op"], s["width"], s["rep"]) == (op, width, rep)
            assert positive(s["ns"]) and positive(s["span"]) and s["ns"] <= s["span"]
            assert len(s["nodes"]) == nodes
            for node in s["nodes"]:
                assert set(node) == {"cpu_us", "rx", "tx"}
                assert all(type(x) is int and x >= 0 for x in node.values())
            for k in ("cpu_us", "rx", "tx"):
                assert sum(n[k] for n in s["nodes"]) > 0
            if mode:
                fields.update(("create", "parts", "complete", "times"))
                count = part_count(rep) if mode == -1 else 8
                expected += count
                times = s["times"]
                assert len(times) == count and all(positive(t) for t in times)
                assert all(positive(s[k]) for k in ("create", "parts", "complete"))
                assert sum(max(times[i:i+width]) for i in range(0,count,width)) <= s["parts"]
                assert s["create"] + s["parts"] + s["complete"] <= s["ns"]
            if rep == 32:
                fields.add("stages")
            assert set(s) == fields
        stages = group[-1]["stages"]
        assert len(stages) == nodes
        for row in stages:
            assert set(row) <= set(STAGES)
            for count, ns in row.values():
                assert positive(count) and type(ns) is int and ns >= 0
        observed = sum(row.get(STAGES[0], (0, 0))[0] for row in stages)
        assert observed == expected, (b["route"], mode, observed, expected)
        durations = [sum(row.get(k, (0, 0))[1] for row in stages)/33/1e6 for k in STAGES]
        yield op, width, group[3:], observed, durations


def fuse(b, minimal=False, wave=False, dsync=False):
    methods = ("put", "compact", "minimal") if minimal else METHODS
    if wave:
        methods = ("put", "minimal", "wave")
    if dsync:
        methods = ("put", "wave", "dsync")
    rows = b["samples"]
    assert len(rows) == 36*3
    checks = ["PASS persistent "+methods[-1]]
    if b["route"] != "N1":
        n = int(b["checks"][1].split()[-1])
        assert n in ((1,) if b["route"] == "A" else (2,3,4))
        checks.append(f"PASS successful PUT backends {n}")
    assert b["checks"] == checks+[f'PASS {b["route"]} complete, no remaining mounts',
                                  "PASS cleanup "+b["run"]]
    result = {m: [] for m in methods}
    for i, s in enumerate(rows):
        rep, pos = divmod(i, 3)
        variant = list(permutations(methods))[(rep+3*b["round"])%6][pos]
        extra = set()
        if dsync and variant != "put":
            extra = {"edit_ns","install_ns"}
            assert all(positive(s[k]) for k in extra)
            assert s["edit_ns"] + s["install_ns"] <= s["ns"] - s["sync_ns"]
        assert set(s) == FIELDS | {"overlap"} | extra
        assert s["variant"] == variant and s["rep"] == rep
        assert s["offset"] == rep%8*8*MIB + 42 + rep*7919
        assert positive(s["ns"]) and positive(s["sync_ns"]) and s["sync_ns"] <= s["ns"]
        upload, requests = {"put": (64,4), "parallel": (8,15),
                            "compact": (5,7+part_count(rep)),
                            "dsync": (5,9+int(rep%8 != 0)),
                            "wave": (5,9+int(rep%8 != 0)),
                            "minimal": (5,9+int(rep%8 != 0))}[variant]
        assert (s["upload"],s["copied"],s["download"]) == (upload*MIB,(64-upload)*MIB,0)
        assert s["requests"] == requests and s["http"] > s["upload"]
        assert 0 <= s["overlap"] <= min(4,max(0,requests-8))
        if rep >= 6:
            result[variant].append(s)
    return result


def line(*values):
    print("|"+"|".join(f"{v:.3f}" if isinstance(v,float) else str(v) for v in values)+"|")


def report(batches, mode, run, commit):
    server = mode == "sweep"
    target, control = ("minimal","compact") if mode == "minimal" else ("compact","parallel")
    if mode == "dsync":
        target, control = "dsync", "wave"
    if mode == "wave":
        target, control = "wave", "minimal"
    assert len(batches) == 6 and run.isdecimal() and re.fullmatch("[a-f0-9]{40}",commit)
    identities, hosts, ids = set(), {}, set()
    failures = 0
    timing = []
    header = ["Route","Round","Method"]
    if server:
        header += ["Width","p50 ms","p95 ms","Parts p50 ms","CPU p50 ms","RX MiB","TX MiB",
                   "Encodes","Encode ms","Rename ms","Integrity ms","Admission ms","Setup ms","Lock ms"]
    else:
        header += ["p50 ms","p95 ms","Sync p95 ms","vs PUT %","vs wave %" if mode == "dsync" else "vs minimal %" if mode == "wave" else "vs compact %" if mode == "minimal" else "vs fixed %","Upload MiB",
                   "Copy MiB","Requests avg","HTTP MiB avg"]
    line(*header)
    line(*["---"]*len(header))
    for b, (route, rnd) in zip(batches, [(r,n) for r in ROUTES for n in (1,2)]):
        assert (b["route"], b["round"], b["workflow"], b["commit"]) == (route,rnd,run,commit)
        assert re.fullmatch("rff-[a-f0-9]{16}",b["run"]) and b["run"] not in ids
        ids.add(b["run"])
        assert re.fullmatch("[1-9][0-9]*", b["attempt"])
        assert hosts.setdefault(route,b["kernel"]) == b["kernel"]
        if not server:
            assert re.fullmatch("[a-f0-9]{64}",b["digest"])
        identities.add((b["attempt"],b.get("digest")))
        for s in b["samples"]:
            assert all(s[k] == b[k] for k in ("run","round","route"))
        if server:
            for op, width, rows, count, stages in sweep(b):
                def total(k):
                    return median(sum(n[k] for n in r["nodes"]) for r in rows)
                times = [s["ns"] for s in rows]
                line(route,rnd,op,width,median(times)/1e6,p95(times)/1e6,
                     median(r["parts"] for r in rows)/1e6 if width else "—",
                     total("cpu_us")/1e3,total("rx")/MIB,total("tx")/MIB,count,
                     *(stages if width else ["—"]*len(stages)))
        else:
            groups = fuse(b, mode == "minimal", mode == "wave", mode == "dsync")
            tail = {k:p95([r["ns"] for r in rows]) for k,rows in groups.items()}
            failures += 10*tail[target] > 11*tail["put"]
            for name,rows in groups.items():
                if mode in ("wave","dsync"):
                    write = [s["ns"] - s["sync_ns"] for s in rows]
                    ranked = sorted(rows, key=lambda s: s["ns"])[28]
                    timing.append((route, rnd, name, median(write)/1e6, p95(write)/1e6,
                                   ranked["rep"], (ranked["ns"]-ranked["sync_ns"])/1e6,
                                   ranked["sync_ns"]/1e6, (tail[name]-1.1*tail["put"])/1e6))
                line(route,rnd,name,median(s["ns"] for s in rows)/1e6,tail[name]/1e6,
                     p95([s["sync_ns"] for s in rows])/1e6,
                     100*(tail[name]/tail["put"]-1),100*(tail[name]/tail[control]-1),
                     rows[0]["upload"]//MIB,rows[0]["copied"]//MIB,
                     sum(s["requests"] for s in rows)/30,sum(s["http"] for s in rows)/30/MIB)
    assert len(identities) == 1
    if not server:
        print(f"\n{failures} / 6 {target} p95 > PUT + 10% / 超出预算")
    if timing:
        print("\n## Write time and total rank 29 / 写入耗时与总耗时第 29 位样本（ms）\n")
        line("Route","Round","Method","Write p50","Write p95","Rep at rank 29",
             "Write at rank 29","Sync at rank 29","Total p95 − 1.1 × PUT p95")
        line(*["---"]*9)
        for row in timing:
            line(*row)
    return failures


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("mode",choices=("sweep","compact","minimal","wave","dsync"))
    cli.add_argument("source",type=Path)
    cli.add_argument("--run",required=True)
    cli.add_argument("--commit",required=True)
    cli.add_argument("--pack",type=Path)
    cli.add_argument("--require-budget",action="store_true")
    args = cli.parse_args()
    if args.source.is_dir():
        batches = list((counters if args.mode == "sweep" else collect)(args.source))
        for b in batches:
            for sample in b["samples"]:
                for node in sample.get("stages", []):
                    for k in set(node)-set(STAGES):
                        del node[k]
    else:
        batches = [parse(l) for l in args.source.read_text().splitlines()]
    exceeded = report(batches, args.mode, args.run, args.commit)
    if args.pack:
        with args.pack.open("x") as f:
            for b in batches:
                print(json.dumps(b,separators=(",",":")),file=f)
    if args.require_budget and exceeded:
        raise SystemExit(2)
