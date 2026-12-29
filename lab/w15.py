"""Run inside the isolated non-root W09 worker. Setup and verification bypass nginx."""
import json
import os
from pathlib import Path
import subprocess
import threading
from time import perf_counter_ns as clock, sleep

from w05 import events, session
from w15_cases import DIGEST, cases, edits
from write_contract import bucket, client, put, read, status

if not __debug__ or os.getuid() == 0:
    raise SystemExit("Requires assertions and an unprivileged mount owner")


def traffic(name):
    sleep(.02)
    roles = {}
    for line in events:
        method, code, length, body, request, response, uri, *timing = line.split()
        assert len(timing) in (0,2)
        key = uri.split("/", 2)[-1]
        role = ("target" if key == name else "bucket" if uri.rstrip("/") == "/" + bucket
                else "backup" if key.endswith("~") else "temporary")
        row = roles.setdefault(role, dict(download=0, upload=0, http=0, calls={}))
        code = int(code)
        assert code < 300 or (method == "GET" and code == 304 and body == "0") or (code == 404 and method == "HEAD"), (method, code)
        call = method + str(code)
        row["calls"][call] = row["calls"].get(call, 0) + 1
        row["http"] += int(request) + int(response)
        if code == 206:
            row["download"] += int(body)
        if method == "PUT":
            row["upload"] += int(length)
            if timing:
                row["upstream_ms"] = [round(float(t)*1000) for t in timing]
    return roles


def run(path, op, changes):
    if op in ("vim", "sed"):
        cmd = (["sed", "-i", "s/^a/b/", path.name] if op == "sed" else
               ["vim", "-Nu", "NONE", "-i", "NONE", "-n", "-es",
                "-c", "set backupdir=. backupskip= writebackup nobackup backupcopy=no fsync",
                "-c", "s/^a/b/", "-c", "wq", path.name])
        start = clock()
        subprocess.run(cmd, cwd=path.parent, check=True, timeout=30)
        return {"total": clock() - start}
    flags = os.O_RDWR
    if op == "create":
        flags |= os.O_CREAT | os.O_EXCL
    if op in ("empty", "short", "rewrite"):
        flags |= os.O_TRUNC
    start = clock()
    fd = os.open(path, flags, 0o600)
    opened = clock()
    try:
        for offset, payload in changes:
            assert os.pwrite(fd, payload, offset) == len(payload)
        if op in ("grow", "shrink"):
            size = os.fstat(fd).st_size
            os.ftruncate(fd, size // 2 if op == "shrink" else size + 4096)
        written = clock()
        os.fsync(fd)
        if op == "twosync":
            os.fsync(fd)
        synced = clock()
    finally:
        os.close(fd)
    closed = clock()
    return dict(open=opened-start, write=written-opened, sync=synced-written,
                close=closed-synced, total=closed-start)


def trial(mount, stage, proc, op, size, rep, name, original):
    changes = [(pos, b"b" * n) for pos, n in edits(op, size, rep)]
    model = bytearray() if op in ("empty", "short", "rewrite", "create") else bytearray(original)
    for pos, payload in changes:
        model[pos:pos+len(payload)] = payload
    if op == "grow":
        model.extend(bytes(4096))
    if op == "shrink":
        del model[size // 2:]
    if op in ("vim", "sed"):
        model[0] = ord("b")
    stop = threading.Event()
    peak = 0

    def sample():
        nonlocal peak
        while not stop.is_set():
            try:
                peak = max(peak, sum(p.stat().st_blocks * 512 for p in stage.iterdir()))
            except FileNotFoundError:
                pass
            stop.wait(.002)

    monitor = threading.Thread(target=sample)
    monitor.start()
    try:
        times = run(mount / name, op, changes)
    finally:
        stop.set()
        monitor.join()
    roles = traffic(name)
    assert read(name) == model
    rss = Path(f"/proc/{proc.pid}/status").read_text().split("VmHWM:")[1].split()[0]
    return dict(op=op, size=size, rep=rep, roles=roles, ns=times, rss_kib=int(rss),
                stage_bytes=peak, verified=len(model),
                logical=None if op in ("vim", "sed") else sum(len(x) for _, x in changes))


if __name__ == "__main__":
    group = os.environ["W15_GROUP"]
    mode = os.environ["W15_MODE"]
    assert mode in ("smoke", "full")
    for op, size in cases(group):
        for rep in range(1 if mode == "smoke" else 33):
            name = f"bench-{op}-{size}-{rep}"
            original = b"a" * (size - 1) + b"\n"
            if op != "create":
                assert put(name, original) == 200
            info = dict(run=bucket, route=os.environ["BENCH_ROUTE"], group=group,
                        round=int(os.environ["W15_ROUND"]), mode=mode, digest=DIGEST)
            try:
                with session() as (mnt, stage, proc):
                    sleep(.025)
                    events.seek(0, 2)
                    row = trial(mnt, stage, proc, op, size, rep, name, original)
                assert status(client.delete_object, Key=name) == 204
            except Exception as exc:
                print(json.dumps(dict(**info, op=op, size=size, rep=rep, failure=type(exc).__name__)))
                raise
            print(json.dumps(dict(**info, **row), separators=(",", ":")))
