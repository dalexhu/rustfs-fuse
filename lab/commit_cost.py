"""Replay isolated SDK/container and persistent FUSE runs, without pooling routes."""
import argparse
import json
from itertools import permutations
from pathlib import Path
import re
from statistics import median
from w17_client_check import collect, parse, ROUTES, PART, SIZE, FIELDS
from summarize_w16 import p95

OPS = ("empty", "small", "put", "copy")
METHODS = ("put", "parallel", "smart")


def counters(root):
    for route in ROUTES:
        folder = root / route
        host = (folder/"host.txt").read_text().splitlines()
        assert any(s.startswith("runner=github-hosted arch=X64 ") for s in host)
        kernel, = [s.split()[1] for s in host if s.startswith("Linux ") and s.endswith(" x86_64")]
        workflow, attempt, commit = host[-1].split()
        for number in (1, 2):
            log = (folder/f"{number}.log").read_text().splitlines()
            run = log[0].split()[1]
            layout = "single" if route == "N1" else "memory"
            assert log[0] == f"lab={layout} {run}"
            assert log[-1] == f"PASS cleanup {run}"
            if route != "N1":
                info, _ = json.JSONDecoder().raw_decode("\n".join(log[1:]))
                assert info["backend"]["onlineDisks"] == 16 and len(info["servers"]) == 4
                assert all(n["state"] == "online" and n["drives"] == 4 for n in info["servers"])
            yield dict(route=route, run=run, round=number, workflow=workflow, attempt=attempt,
                       commit=commit, kernel=kernel, checks=[log[-1]],
                       samples=[parse(s) for s in log if s.startswith('{"run"')])


def positive(x):
    return type(x) is int and x > 0


def server_sample(s, op, route):
    fields = set("run route round rep op ns nodes span".split())
    if op == "copy":
        fields.update(("create", "parts", "complete", "times"))
        assert len(s["times"]) == 8 and all(positive(t) for t in s["times"])
        phases = [s[k] for k in ("create", "parts", "complete")]
        assert all(map(positive, phases)) and sum(phases) <= s["ns"]
        assert max(s["times"][:4])+max(s["times"][4:]) <= s["parts"]
    assert set(s) == fields and s["op"] == op and positive(s["span"]) and s["span"] >= s["ns"]
    assert len(s["nodes"]) == (1 if route == "N1" else 4)
    for n in s["nodes"]:
        assert set(n) == {"rx", "tx", "cpu_us"}
        assert all(type(x) is int and x >= 0 for x in n.values())
    for name in ("rx", "tx", "cpu_us"):
        assert sum(n[name] for n in s["nodes"]) > 0


def decision(history, rep, periodic=False):
    if rep < 6:
        return bool(rep % 2)
    put, copy = (sorted(h[-5:]) for h in history)
    faster = copy[len(copy)//2]*100 < put[len(put)//2]*95
    return faster ^ (periodic and rep%16 == 15)


def fuse_sample(s, method, rep, history, periodic):
    fields = FIELDS | {"overlap"}
    assert s["variant"] == method and s["offset"] == rep%8*PART+42+rep*7919
    assert positive(s["sync_ns"]) and s["sync_ns"] <= s["ns"]
    copy = method == "parallel"
    if method == "smart":
        fields.add("decision_ns")
        copy = decision(history, rep, periodic)
        assert positive(s["decision_ns"]) and s["decision_ns"] <= s["sync_ns"]
        history[int(copy)].append(s["decision_ns"])
    assert set(s) == fields and s["download"] == 0
    assert s["copied"] == (7*PART if copy else 0) and s["upload"] == SIZE-s["copied"]
    assert all(type(s[k]) is int for k in ("requests", "http", "upload", "copied", "overlap", "download"))
    assert s["requests"] == (15 if copy else 4) and s["http"] > s["upload"]
    assert 0 <= s["overlap"] <= (4 if copy else 0)


def check(batch, server, periodic=False):
    route, num, run = (batch[k] for k in ("route", "round", "run"))
    checks = [f"PASS cleanup {run}"]
    if not server:
        assert re.fullmatch("[0-9a-f]{64}", batch["digest"])
        checks.insert(0, f"PASS {route} complete, no remaining mounts")
        if route != "N1":
            count = int(batch["checks"][1].split()[-1])
            assert count in ((1,) if route == "A" else (2, 3, 4))
            checks.insert(0, f"PASS successful PUT backends {count}")
        checks.insert(0, "PASS persistent smart")
    assert checks == batch["checks"]
    fields = set("route run round workflow attempt commit kernel checks samples".split())
    assert set(batch) == (fields if server else fields | {"digest"})
    methods, warm, shift = (OPS, 3, 7) if server else (METHODS, 6, 3)
    groups = {k: [] for k in methods}
    history = ([], [])
    orders = list(permutations(methods))
    assert len(batch["samples"]) == (warm+30)*len(methods)
    rows = iter(batch["samples"])
    for rep in range(warm+30):
        for name in orders[(rep+shift*num)%len(orders)]:
            s = next(rows)
            assert all(s[k] == batch[k] for k in ("run", "route", "round"))
            assert type(s["rep"]) is int and s["rep"] == rep and positive(s["ns"])
            if server:
                server_sample(s, name, route)
            else:
                fuse_sample(s, name, rep, history, periodic)
            if rep >= warm:
                groups[name].append(s)
    return groups


def report(records, server, workflow, commit, periodic=False):
    assert re.fullmatch("[0-9a-f]{40}", commit) and workflow.isdecimal()
    over = 0
    seen, builds, hosts = set(), set(), {}
    assert len(records) == 6
    columns = ("CPU p50 ms|CPU p95 ms|RX MiB|TX MiB|Create ms|Parts ms|Complete ms|Span gap ms"
               if server else "fsync p95 ms|Copies|Upload MiB avg|Requests avg|p95 vs PUT %|p95 vs fixed %|Save at p95|MiB avg incl. warmups")
    header = "Route|Round|Method|p50 ms|p95 ms|"+columns
    print("|"+header+"|")
    print("|---"*(header.count("|")+1)+"|")
    for b, (route, n) in zip(records, [(r, n) for r in ROUTES for n in (1, 2)]):
        assert b["route"] == route and type(b["round"]) is int and b["round"] == n
        assert re.fullmatch("rff-[a-f0-9]{16}", b["run"]) and b["run"] not in seen
        seen.add(b["run"])
        assert b["workflow"] == workflow and b["commit"] == commit
        assert re.fullmatch("[1-9][0-9]*", b["attempt"])
        assert re.fullmatch("[a-zA-Z0-9_.+-]+", b["kernel"])
        assert hosts.setdefault(route, b["kernel"]) == b["kernel"]
        builds.add((b["attempt"], b.get("digest")))
        groups = check(b, server, periodic)
        if not server:
            base, chosen = (p95([r["ns"] for r in groups[k]]) for k in ("put", "smart"))
            over += int(10*chosen > 11*base)
        for name, rows in groups.items():
            ns = [r["ns"] for r in rows]
            values = [median(ns)/1e6, p95(ns)/1e6]
            if server:
                def total(k):
                    return [sum(x[k] for x in r["nodes"]) for r in rows]
                values.extend((median(total("cpu_us"))/1e3, p95(total("cpu_us"))/1e3,
                               median(total("rx"))/2**20, median(total("tx"))/2**20))
                values.extend(median(r[k] for r in rows)/1e6 if name == "copy" else None
                              for k in ("create", "parts", "complete"))
                values.append(median(r["span"]-r["ns"] for r in rows)/1e6)
            else:
                values.extend((p95([r["sync_ns"] for r in rows])/1e6,
                               sum(bool(r["copied"]) for r in rows),
                               sum(r["upload"] for r in rows)/30/2**20,
                               sum(r["requests"] for r in rows)/30))
                values.extend(100*(p95(ns)/p95([r["ns"] for r in groups[m]])-1)
                              for m in METHODS[:2])
                all_saves = [r for r in b["samples"] if r["variant"] == name]
                values.extend((sorted(rows, key=lambda r: r["ns"])[28]["rep"]+1,
                               sum(r["upload"] for r in all_saves)/36/2**20))
            line = "|".join("—" if x is None else str(x) if type(x) is int else f"{x:.3f}" for x in values)
            print(f"|{route}|{n}|{name}|{line}|")
    assert len(builds) == 1
    if not server:
        print(f"\n{over} / 6 smart p95 > PUT + 10% / 超出预算")
    return over


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=("server", "smart"))
    cli.add_argument("source", type=Path)
    cli.add_argument("--run", required=True)
    cli.add_argument("--commit", required=True)
    cli.add_argument("--pack", type=Path)
    cli.add_argument("--require-budget", action="store_true")
    cli.add_argument("--periodic", action="store_true", help="replay the first smart experiment")
    args = cli.parse_args()
    server = args.mode == "server"
    if args.source.is_dir():
        data = list((counters if server else collect)(args.source))
    else:
        data = [parse(line) for line in args.source.read_text().splitlines()]
    over = report(data, server, args.run, args.commit, args.periodic)
    if args.pack:
        args.pack.write_text("".join(json.dumps(b, separators=(",", ":"))+"\n" for b in data))
    if args.require_budget and over:
        raise SystemExit(2)
