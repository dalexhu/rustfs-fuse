"""Paired alpha.2 / W16 saves and failure checks in a disposable W09 worker."""
import errno
from itertools import permutations
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from w05 import args, env, events, session
from w15 import trial
from w15_cases import DIGEST, LIMIT, MIB
from write_contract import bucket, client, put, read, status
from rust_editor import fails, session as retained

if not __debug__ or os.getuid() == 0:
    raise SystemExit("run as the non-root lab user with assertions enabled")

BASE = "/tmp/rustfs-fuse-v0.2.0-alpha.2-linux-x86_64/rustfs-fuse"


if os.getenv("RFF_ARM_TRIAL")=="1":
    BASE = "/tmp/arm-base"
    DIGEST = os.environ["BASE_DIGEST"]


def save_pair(op, size, rep, number, route, storage=False):
    key = f"bench-{op}-{size}-{rep}"
    original = b"a" * (size - 1) + b"\n"
    control = {"linked":"buffered","buffered":"barrier","barrier":"direct","direct":"paired","paired":"data","data":"retire","retire":"eager"}.get(os.environ["RFF_SYNC_TRACE"], "serial")
    order = list(permutations(("base", control, "w16")))[(rep + 3*number) % 6]
    hashing = os.environ["W16_GROUP"]=="hash"
    ahead = os.environ["W16_GROUP"]=="ahead"
    pool = ahead or os.environ["W16_GROUP"]=="pool"
    guard = pool or os.environ["W16_GROUP"]=="guard"
    early = guard or os.environ["W16_GROUP"]=="early"
    if early:
        order = list(permutations(("linked","pool" if pool else "w16","ahead" if ahead else "early")))[(rep+number*3)%6]
    if hashing:
        order = ("linked","w16") if (rep+number)%2 else ("w16","linked")
    if storage:
        order = ("disk","ram") if (rep+number)%2 else ("ram","disk")
    for variant in order:
        assert put(key, original) == 200
        mode = control if variant == control else os.environ["RFF_SYNC_TRACE"]
        if early:
            env["RFF_PUT_HASH"]={"ahead":"ahead","pool":"pool","linked":"control","w16":"reuse","early":"early" if guard else "probe"}[variant]
        if hashing:
            env["RFF_PUT_HASH"] = "reuse" if variant=="w16" else "control"
        env["RFF_SYNC_TRACE"] = mode
        env["RFF_OPEN_TRACE"] = str(int(control in ("paired","direct","barrier","buffered")))
        env["RFF_BARRIER_TRACE"] = str(int(control in ("direct","barrier","buffered")))
        with tempfile.TemporaryFile() as trace:
            binary = BASE if variant == "base" else "/client"
            with session(binary=binary, stderr=trace, stage_parent="/scratch" if storage and variant=="ram" else None) as (mnt, stage, proc):
                time.sleep(.025)
                events.seek(0, 2)
                row = trial(mnt, stage, proc, op, size, rep, key, original)
            if variant != "base":
                trace.seek(0)
                line, = [r.decode().split() for r in trace if r.startswith(b"sync_ns ")]
                assert line[:2] == ["sync_ns", mode]
                if control in ("direct","barrier","buffered"):
                    trace.seek(0)
                    dirs = [int(r.split()[1]) for r in trace if r.startswith(b"dir_ns ")]
                    assert len(dirs)==3,dirs
                    row["dirs"] = dirs
                    if op=="byte":
                        trace.seek(0)
                        first, = [r.split() for r in trace if r.startswith(b"editing_ns ")]
                        row["first"] = list(map(int,first[1:]))
                if control in ("paired","direct","barrier","buffered") and op != "byte":
                    trace.seek(0)
                    rec, = [r.split() for r in trace if r.startswith(b"open_ns ")]
                    row["opening"] = dict(zip(("remote","temp","overlap","install"),map(int,rec[1:]),strict=True))
                if hashing or early:
                    trace.seek(0)
                    assert sum(line==b"reuse PUT checksum\n" for line in trace)==int(variant=="w16")
                if ahead:
                    trace.seek(0)
                    assert sum(r==b"prebuilt empty Sending\n" for r in trace)==int(variant=="ahead")
                row["policy"] = mode
                names = "sync read hash guards prepare intent put ack finish".split()
                row["trace"] = dict(zip(names, map(int, line[2:]), strict=True))
        assert status(client.delete_object, Key=key) == 204
        target = row["roles"]["target"]
        if control in ("direct","barrier","buffered"):
            row["upstream_ms"] = target.pop("upstream_ms")
        skip = variant != "base" and op != "byte"
        assert target["download"] == (0 if skip else size), target
        assert target["calls"].get("GET304", 0) == int(skip)
        assert target["calls"]["PUT200"] == 1 and target["upload"] == row["verified"]
        print(json.dumps(dict(run=bucket, route=route, round=number, variant=variant,
                              digest=DIGEST if variant == "base" else os.environ["W16_DIGEST"],
                              **row), separators=(",", ":")))


def export(stage, expected):
    out = stage.parent / "out"
    subprocess.run(["/client", "recover", "--staging-dir", stage, "--export-dir", out],
                   stdout=subprocess.DEVNULL, check=True, timeout=15)
    draft, = out.glob("*.data")
    assert draft.read_bytes() == expected


def crash():
    assert put("crash", b"old") == 200
    with tempfile.TemporaryDirectory() as tmp:
        mnt, stage = Path(tmp)/"mnt", Path(tmp)/"stage"
        mnt.mkdir()
        proc = subprocess.Popen(args(mnt, stage), env=env)
        try:
            for _ in range(200):
                if os.path.ismount(mnt):
                    break
                assert proc.poll() is None
                time.sleep(.05)
            assert os.path.ismount(mnt)
            fd = os.open(mnt/"crash", os.O_WRONLY | os.O_TRUNC)
            try:
                assert os.write(fd, b"draft") == 5
                proc.kill()
                assert proc.wait(timeout=10) == -9
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            if os.path.ismount(mnt) or " - fuse" in Path("/proc/self/mountinfo").read_text():
                subprocess.run(["fusermount3", "-uz", mnt], check=True)
        assert read("crash") == b"old"
        export(stage, b"draft")
    print("PASS killed mount before sync, original retained, offline export")


def safety():
    for name in ("denied", "shared", "replaced", "deleted", "empty", "quota", "meta"):
        assert put(name, b"original") == 200
    with session() as (mnt, stage, _):
        events.seek(0, 2)
        flags = os.O_WRONLY | os.O_TRUNC
        fails(errno.EACCES, lambda: os.open(mnt/"denied", flags))
        time.sleep(.03)
        codes = [line.split()[:2] for line in events]
        assert ["HEAD", "200"] in codes and ["GET", "403"] in codes
        assert not list(stage.glob("*.data")) and read("denied") == b"original"
        print("PASS HEAD succeeds but object GET denied")
        with (mnt/"shared").open("rb", buffering=0) as reader:
            with (mnt/"shared").open("wb", buffering=0) as writer:
                assert reader.read() == b""
                writer.write(b"new")
                assert os.pread(reader.fileno(), 3, 0) == b"new"
        assert read("shared") == b"new"
        (mnt/"empty").write_bytes(b"")
        assert read("empty") == b""
        print("PASS existing descriptor and zero-byte commit")
    for name, code in (("deleted", errno.ESTALE), ("replaced", errno.ESTALE),
                       ("quota", errno.ENOSPC), ("meta", errno.EOPNOTSUPP)):
        with tempfile.TemporaryDirectory() as tmp:
            mnt, stage = Path(tmp)/"mnt", Path(tmp)/"stage"
            mnt.mkdir()
            with retained(mnt, stage, dirty=True, observer=9080):
                fd = os.open(mnt/name, flags)
                try:
                    assert os.write(fd, b"draft") == 5
                    record, = stage.glob("*.json")
                    intent = json.loads(record.read_bytes())
                    assert intent["base_size"] == 8 and intent["base"] and intent["phase"] == "editing"
                    if name == "deleted":
                        assert status(client.delete_object, Key=name) == 204
                    elif name == "replaced":
                        assert put(name, b"external") == 200
                    elif name == "quota":
                        fails(code, lambda: os.pwrite(fd, b"!", 4 * MIB))
                    else:
                        assert put(name, b"original", Metadata={"owner": "test"}) == 200
                    fails(code, lambda: os.fsync(fd))
                finally:
                    fails(code, lambda: os.close(fd))
                assert read(name) == {"deleted": None, "replaced": b"external"}.get(name, b"original")
            export(stage, b"draft")
        print("PASS conflict and draft", name, code)
    crash()


if __name__ == "__main__":
    group = os.environ["W16_GROUP"]
    if group=="extended":
        assert os.environ["RFF_ARM_TRIAL"]=="1" and os.environ["RFF_SYNC_TRACE"]=="linked"
        assert os.environ["BENCH_ROUTE"]=="N1"
        for rep in range(123):
            save_pair("empty",4096,rep,2,"N1")
    elif group in ("local","hash","early","guard","pool","ahead"):
        route=os.environ["BENCH_ROUTE"]
        assert os.environ["RFF_ARM_TRIAL"]=="1" and os.environ["RFF_SYNC_TRACE"]=="linked"
        cases={"N1":[("empty",MIB,1),("empty",4096,2),("rewrite",4096,1)],
               "A":[("byte",MIB,2),("rewrite",4096,1)]}
        if group in ("early","guard","pool","ahead"):
            cases={"N1":[("empty",4096,2)],"A":[("byte",MIB,2)]}
        for op,size,n in cases[route]:
            for rep in range(63 if group in ("guard","pool","ahead") else 33):
                save_pair(op,size,rep,n,route)
    elif group == "storage":
        assert os.environ["W16_MODE"] == "smoke" and os.environ["RFF_SYNC_TRACE"]=="direct"
        route = os.environ["BENCH_ROUTE"]
        assert route in ("A","proxy")
        mounts = Path("/proc/self/mountinfo").read_text().splitlines()
        assert any(" /scratch " in line and " - tmpfs " in line for line in mounts)
        assert os.stat("/scratch").st_dev != os.stat(tempfile.gettempdir()).st_dev
        cases = [("empty",MIB,2),("rewrite",4096,1)] if route=="A" else [("byte",4096,1)]
        for op,size,n in cases+[("short",4096,2)]:
            for i in range(33):
                save_pair(op,size,i,n,route,storage=True)
        print("PASS isolated storage comparison")
    elif group == "safety":
        safety()
    else:
        assert group in ("byte", "empty", "short", "rewrite")
        sizes = (4096, MIB) if os.environ["RFF_SYNC_TRACE"] in ("eager", "retire", "data", "paired", "direct", "barrier", "buffered") else (4096, MIB, LIMIT)
        for length in sizes:
            for i in range(1 if os.environ["W16_MODE"] == "smoke" else 33):
                save_pair(group, length, i, int(os.environ["W16_ROUND"]), os.environ["BENCH_ROUTE"])
