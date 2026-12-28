"""Verify both W17 lab logs offline and optionally save a compact public record."""
import argparse
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
from statistics import median

if not __debug__:
    raise SystemExit("Requires assertions")

PART = 8 << 20
PREFIX = b"a" * PART
BASE = PREFIX + b"tail"
EDIT = PREFIX + b"edit"
OTHER = b"x" + BASE[1:]
SIZE = 8 * PART


def unique(pairs):
    d = dict(pairs)
    assert len(d) == len(pairs), "duplicate key"
    return d


def parse(s):
    return json.loads(s, object_pairs_hook=unique)


def digest(b):
    return sha256(b).hexdigest()


@lru_cache(maxsize=40)
def benchmark_hash(index):
    sha = sha256()
    for i in range(8):
        block = bytearray([i]) * PART
        if index is not None and i == index // PART:
            block[index % PART] ^= 255
        sha.update(block)
    return sha.hexdigest()


def pack(folder, layout):
    code = "N1" if layout == "single" else "D1"
    lines = (folder / f"{code}.log").read_text().splitlines()
    run = lines[0].split()[1]
    name = "single" if code == "N1" else "memory"
    assert lines[0] == f"lab={name} {run}"
    assert lines[-1] == "PASS cleanup " + run
    start = next(i for i, line in enumerate(lines) if line.startswith('{"run"'))
    if code == "N1":
        assert start == 1
    else:
        topology = parse("\n".join(lines[1:start]))
        b = topology["backend"]
        assert b["onlineDisks"] == 16 and b["offlineDisks"] == 0 and b["standardSCParity"] == 4
        assert b["totalSets"] == [1] and b["totalDrivesPerSet"] == [16]
        servers = topology["servers"]
        assert sorted(s["endpoint"] for s in servers) == [f"node{i}:9000" for i in range(1, 5)]
        assert all(s["drives"] == 4 and s["state"] == "online" for s in servers)
        assert len({s["version"] for s in servers}) == 1
    return dict(run=run, layout=layout, cleanup=True, rows=list(map(parse, lines[start:-1])))


def success(reply):
    status, error, tag = reply
    assert status == 200 and error is None and re.fullmatch('"[0-9a-f]{32}(-[0-9]+)?"', tag)


def validate(batch):
    assert set(batch) == {"run", "layout", "rows", "cleanup"}
    run, layout = batch["run"], batch["layout"]
    assert batch["cleanup"] is True and re.fullmatch("rff-[a-f0-9]{16}", run)
    assert layout in ("single", "D1")
    width = 1 if layout == "single" else 4
    rows = iter(batch["rows"])

    def take(case, *fields):
        r = next(rows)
        assert set(r) == {"case", "run", "layout", *fields}
        assert (r["case"], r["run"], r["layout"]) == (case, run, layout)
        return r

    for mode, expected in (("source", OTHER), ("target", b"other"), ("invalid", BASE),
                           ("tail", PREFIX + b"y" * PART + b"tail")):
        row = take(mode, "reads", "reply", "outstanding")
        assert row["reads"] == [digest(expected)] * width
        assert row["outstanding"] in (0, 1)
        if mode == "tail":
            success(row["reply"])
            assert row["outstanding"] == 0
        elif mode == "invalid":
            assert row["reply"] == [400, "InvalidPart", None]
        else:
            assert row["reply"] == [412, "PreconditionFailed", None]

    races = Counter()
    for pair in (["SS"] if width == 1 else map("".join, combinations("ABCD", 2))):
        for direction, order in enumerate((pair, pair[::-1])):
            for mode in ("MP", "MM"):
                row = take("race", "order", "mode", "direction", "replies", "reads")
                assert (row["order"], row["direction"], row["mode"]) == (order, direction, mode)
                replies = row["replies"]
                codes = [r[0] for r in replies]
                assert sorted(codes) in ([200, 412], [200, 409])
                win = codes.index(200)
                success(replies[win])
                status, err, tag = replies[1-win]
                assert tag is None and re.fullmatch("[A-Za-z]+", err)
                races[status] += 1
                data = EDIT if not win else (b"external" if mode == "MP" else PREFIX + b"save")
                assert row["reads"] == [digest(data)] * width

    for step in ("copy", "upload", "finish", "abort"):
        modes = ["conflict", "lost", "kill"]
        if step in ("copy", "finish"):
            modes.append("embedded")
        for fault in modes:
            r = take("fault", "step", "fault", "attempts", "backend", "result", "draft", "reads", "outstanding")
            assert (step, fault) == (r["step"], r["fault"]) and r["attempts"] == 1
            stale = fault == "conflict" and step in ("copy", "finish")
            committed = step == "finish" and fault in ("lost", "kill")
            code = None if fault == "embedded" else 412 if stale else 204 if step == "abort" else 200
            result = dict(lost="transport", kill="killed", embedded="InternalError",
                          conflict="PreconditionFailed" if stale else "ok")[fault]
            expected = OTHER if fault == "conflict" else EDIT if committed else BASE
            assert r["draft"] == digest(EDIT) and r["reads"] == [digest(expected)] * width
            assert r["backend"] == code and r["result"] == result
            assert r["outstanding"] == int(not committed and step != "abort")

    times = {"put": [], "copy": []}
    for rep in range(33):
        pos = (rep * 7919 + 42) % PART + (rep % 8) * PART
        for i, mode in enumerate(("put", "copy") if rep % 2 == 0 else ("copy", "put")):
            r = take("bench", "rep", "mode", "index", "offset", "ns", "sent", "sha256", "download")
            assert (r["rep"], r["index"], r["mode"], r["offset"]) == (rep, i, mode, pos)
            assert r["download"] == SIZE and r["sha256"] == benchmark_hash(None if i else pos)
            if mode == "copy":
                assert r["sent"] == dict(GetObject=1, CreateMultipartUpload=1, UploadPart=1, upload=PART,
                                         UploadPartCopy=7, copied=7*PART, CompleteMultipartUpload=1)
            else:
                assert r["sent"] == dict(GetObject=1, PutObject=1, upload=SIZE)
            assert type(r["ns"]) is int and r["ns"] > 0
            if rep >= 3:
                times[mode].append(r["ns"] / 1e6)
    assert take("clean", "pending")["pending"] == 0
    assert next(rows, None) is None
    return races, times


def report(batches, require_budget=False):
    assert [r["layout"] for r in batches] == ["single", "D1"]
    assert len({r["run"] for r in batches}) == 2
    checked = [validate(r) for r in batches]
    print("| Lab | Run | 200 + 412 | 200 + 409 | PUT p50 ms | p95 | Copy p50 ms | p95 | p95 delta |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    over = []
    for b, (races, times) in zip(batches, checked):
        p, c = sorted(times["put"]), sorted(times["copy"])
        delta = 100 * (c[28] / p[28] - 1)
        if c[28] > 1.1 * p[28]:
            over.append(b["layout"])
        print(f'| {b["layout"]} | {b["run"]} | {races[412]} | {races[409]} | '
              f'{median(p):.2f} | {p[28]:.2f} | {median(c):.2f} | {c[28]:.2f} | {delta:+.2f}% |')

    if require_budget and over:
        raise SystemExit("Copy p95 exceeds PUT by more than 10% on " + ", ".join(over))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--pack", type=Path)
    cli.add_argument("--require-budget", action="store_true", help="also fail on S3 p95 regression over 10%%")
    opts = cli.parse_args()
    if opts.source.is_dir():
        batches = [pack(opts.source, layout) for layout in ("single", "D1")]
    else:
        batches = [parse(s) for s in opts.source.read_text().splitlines()]
    report(batches, opts.require_budget)
    if opts.pack:
        assert opts.source.is_dir()
        with opts.pack.open("x") as f:
            for b in batches:
                print(json.dumps(b, separators=(",", ":")), file=f)
