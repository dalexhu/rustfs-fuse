"""Validate all W15 baseline cells. Accept downloaded Actions folders or a packed evidence file."""
import argparse
from collections import Counter
import gzip
import json
import math
from pathlib import Path
import re
from statistics import median

from w15_cases import DIGEST, GROUPS, cases, edits

ROUTES = ("N1", "A", "proxy")
if not __debug__:
    raise SystemExit("W15 requires assertions")


def unique(items):
    result = dict(items)
    assert len(result) == len(items), "duplicate field"
    return result


def parse(text):
    return json.loads(text, object_pairs_hook=unique)


def extract(folder):
    """Only export known event fields and aliases. Drop unrelated console output."""
    assert {p.name for p in folder.iterdir()} == {f"{r}-{g}" for r in ROUTES for g in GROUPS}
    for route in ROUTES:
        for group in GROUPS:
            base = folder / f"{route}-{group}"
            assert sorted(p.name for p in base.iterdir()) == ["1.log", "2.log", "host.txt"]
            host = (base / "host.txt").read_text().splitlines()
            assert any(s.startswith("runner=github-hosted arch=X64 ") for s in host)
            workflow, attempt, commit = host[-2].split()
            kernel, = [s.split()[1] for s in host if s.startswith("Linux ") and s.endswith(" x86_64")]
            assert host[-1].startswith("amd64 sha256:")
            for number in (1, 2):
                lines = (base / f"{number}.log").read_text().splitlines()
                kind = "single" if route == "N1" else "memory"
                run = lines[0].split()[1]
                assert lines[0] == f"lab={kind} {run}"
                assert lines.count(f"w15 {route} {run}") == 1
                assert lines.count("rustfs-fuse-v0.2.0-alpha.2-linux-x86_64.tar.gz: OK") == 1
                assert lines.count("rustfs-fuse 0.2.0-alpha.2") == 1
                assert lines[-2:] == [f"PASS {route} complete, no remaining mounts", f"PASS cleanup {run}"]
                if route != "N1":
                    info, _ = json.JSONDecoder().raw_decode("\n".join(lines[1:]))
                    assert info["backend"]["onlineDisks"] == 16
                    assert len(info["servers"]) == 4
                    assert all(s["state"] == "online" and s["drives"] == 4 for s in info["servers"])
                backends = [int(s.split()[-1]) for s in lines if s.startswith("PASS successful PUT backends ")]
                counters = {}
                for s in lines:
                    if s.startswith("NODE "):
                        _, phase, node, *values = s.split()
                        assert len(values) == 4 and phase in ("before", "after")
                        key = phase + node
                        assert key not in counters
                        counters[key] = [None if v == "na" else int(v) for v in values]
                yield dict(route=route, group=group, round=number, run=run, kernel=kernel,
                           worker=host[-1].split(":")[1], workflow=workflow, attempt=attempt,
                           commit=commit, backends=backends, cleanup=True, nodes=counters,
                           samples=[parse(s) for s in lines if s.startswith('{"run"')])


def checked(row, op, size):
    assert set(row) == set("run route group round mode digest op size rep roles ns rss_kib stage_bytes verified logical".split())
    assert row["digest"] == DIGEST and row["mode"] == "full"
    assert row["op"] == op and row["size"] == size
    editor = op in ("vim", "sed")
    length = {"empty": 0, "short": 4096, "shrink": size // 2, "grow": size + 4096,
              "append": size + 1}.get(op, size)
    assert row["verified"] == length
    logical = None if editor else sum(n for _, n in edits(op, size, row["rep"]))
    assert row["logical"] == logical
    times = row["ns"]
    assert set(times) == ({"total"} if editor else {"open", "write", "sync", "close", "total"})
    assert all(type(v) is int and v > 0 for v in times.values())
    assert editor or sum(times.values()) == 2 * times["total"]
    assert type(row["rss_kib"]) is int and row["rss_kib"] > 0
    assert type(row["stage_bytes"]) is int and row["stage_bytes"] >= 0
    calls = Counter()
    totals = Counter()
    roles = row["roles"]
    assert "target" in roles and set(roles) <= {"target", "temporary", "backup", "bucket"}
    for role, values in roles.items():
        assert set(values) == {"calls", "download", "upload", "http"}
        assert values["calls"] and all(re.fullmatch("(HEAD200|HEAD404|GET206|GET200|PUT200|DELETE204)", k)
                                       and type(n) is int and n > 0 for k, n in values["calls"].items())
        calls.update(values["calls"])
        for k in ("download", "upload", "http"):
            assert type(values[k]) is int and values[k] >= 0
            totals[k] += values[k]
        assert values["http"] > values["download"] + values["upload"]
        if role == "bucket":
            assert values["download"] == values["upload"] == 0
    down, up = totals["download"], totals["upload"]
    if editor:
        other = "backup" if op == "vim" else "temporary"
        assert roles[other]["upload"] == size and roles["target"]["upload"] == size
        assert calls["PUT200"] == 2 and calls["DELETE204"] == (2 if op == "vim" else 1)
        assert down == (4 if op == "vim" else 2) * size and up == 2 * size
    else:
        assert down == (0 if op == "create" else size)
        assert up == (0 if op == "noop" else length)
        assert calls["PUT200"] == int(op != "noop") and not calls["DELETE204"]
    assert totals["http"] > down + up
    return {**{k: v / 1e6 for k, v in times.items()}, "requests": sum(calls.values()),
            "D": down, "U": up, "C": 0, "http": totals["http"], "L": logical,
            "stage": row["stage_bytes"], "rss": row["rss_kib"]}


def aggregate(records):
    expected = {(r, g, n) for r in ROUTES for g in GROUPS for n in (1, 2)}
    runs, identity, hosts = set(), set(), {}
    cells = []
    for meta in records:
        assert set(meta) == set("route group round run kernel worker workflow attempt commit backends cleanup nodes samples".split())
        route, group, number = meta["route"], meta["group"], meta["round"]
        expected.remove((route, group, number))
        run = meta["run"]
        assert re.fullmatch("rff-[a-f0-9]{16}", run) and run not in runs and meta["cleanup"] is True
        runs.add(run)
        identity.add((meta["workflow"], meta["attempt"], meta["commit"]))
        assert meta["workflow"].isdigit() and meta["attempt"].isdigit()
        assert int(meta["workflow"]) > 0 and int(meta["attempt"]) > 0
        assert re.fullmatch("[a-f0-9]{40}", meta["commit"])
        assert re.fullmatch("[a-f0-9]{64}", meta["worker"]) and re.fullmatch("[a-zA-Z0-9._+-]+", meta["kernel"])
        host = meta["worker"], meta["kernel"]
        assert hosts.setdefault((route, group), host) == host
        assert meta["backends"] in {"N1": [[]], "A": [[1]], "proxy": [[2], [3], [4]]}[route]
        nodes = meta["nodes"]
        count = 1 if route == "N1" else 4
        assert set(nodes) == {f"{p}{n}" for p in ("before", "after") for n in range(1, count+1)}
        assert all(len(values) == 4 for values in nodes.values())
        for n in range(1, count+1):
            for i, (a, b) in enumerate(zip(nodes[f"before{n}"], nodes[f"after{n}"], strict=True)):
                if i < 2:
                    assert 0 <= a < b
                else:
                    assert a is None or b is None or 0 <= a <= b
        rows = iter(meta["samples"])
        for op, size in cases(group):
            measured = []
            for rep in range(33):
                row = next(rows)
                assert (row["run"], row["route"], row["group"], row["round"], row["rep"]) == (
                    run, route, group, number, rep)
                metrics = checked(row, op, size)
                if rep >= 3:
                    measured.append(metrics)
            cells.append((route, group, number, op, size, measured))
        assert next(rows, None) is None
    assert not expected and len(identity) == 1
    return cells


def table(cells):
    print("| Route | Group | Round | Op | B | L | D | U | C | U/L | (D+U)/L | Req | HTTP B | Stage B max | RSS KiB max | Open ms | p95 | Write ms | p95 | Sync ms | p95 | Close ms | p95 | Total ms | p95 |")
    print("|---" * 25 + "|")
    for route, group, number, op, size, rows in sorted(cells):
        def col(k):
            return sorted(r[k] for r in rows)
        def fmt(v):
            return "-" if v is None else str(v) if isinstance(v, int) else str(round(v, 5))
        logical = rows[0]["L"]
        values = [route, group, number, op, size, fmt(logical)]
        for k in ("D", "U", "C"):
            values.append(median(col(k)))
        for keys in (("U",), ("D", "U")):
            values.append(fmt(median(sum(r[k] for k in keys) / logical for r in rows)) if logical else "-")
        values.extend([median(col("requests")), median(col("http")), max(col("stage")), max(col("rss"))])
        for k in ("open", "write", "sync", "close", "total"):
            if k in rows[0]:
                v = col(k)
                values.extend([fmt(median(v)), fmt(v[math.ceil(.95 * len(v))-1])])
            else:
                values.extend(["-", "-"])
        print("| " + " | ".join(map(str, values)) + " |")


def node_table(records):
    print("\n## Node counters / 节点计数增量\n")
    print("| Route | Group | Round | Run | Node | RX B | TX B | Block read B | Block write B |")
    print("|---" * 9 + "|")
    for m in records:
        nodes = m["nodes"]
        for i in range(1, len(nodes)//2+1):
            delta = [b-a if a is not None and b is not None else "-"
                     for a, b in zip(nodes[f"before{i}"], nodes[f"after{i}"], strict=True)]
            row = [m["route"], m["group"], m["round"], m["run"], i, *delta]
            print("| " + " | ".join(map(str, row)) + " |")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--pack", type=Path)
    cli.add_argument("--run", help="expected Actions run ID")
    cli.add_argument("--commit", help="expected test harness commit")
    args = cli.parse_args()
    if args.source.is_dir():
        records = list(extract(args.source))
    else:
        with gzip.open(args.source, "rt") as f:
            records = [parse(line) for line in f]
    cells = aggregate(records)
    if args.run:
        assert records[0]["workflow"] == args.run
    if args.commit:
        assert records[0]["commit"] == args.commit
    if args.pack:
        assert args.source.is_dir()
        payload = "".join(json.dumps(m, separators=(",", ":")) + "\n" for m in records)
        with args.pack.open("xb") as out:
            out.write(gzip.compress(payload.encode(), mtime=0))
    table(cells)
    node_table(records)


if __name__ == "__main__":
    main()
