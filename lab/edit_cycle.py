"""One cold descriptor per edit. Run inside the isolated W17 FUSE worker."""
from contextlib import ExitStack
from itertools import permutations
from pathlib import Path
import threading
import json
import os
from time import monotonic_ns as clock, sleep

from w17_client import BASE, PART, bucket, check_pending, collect, env, events, put, read, session

number = int(os.environ["W17_ROUND"])
full = os.environ["W17_MODE"] == "full"
methods = ("base","put","dsync") if full else ("put","dsync")


bulk = os.getenv("W17_SMART")=="7"
if bulk:
    methods += ("bulk",)
local = os.getenv("W17_SMART")=="8"
cross = os.getenv("W17_SMART")=="9"
if cross:
    assert full
    methods = ("bulk","parallel","read16","wide")
if local:
    methods = ("bulk","wide","whole")


def sample(stage, stop, peak):
    while not stop.wait(.01):
        try:
            peak[0] = max(peak[0],sum(p.stat().st_blocks*512 for p in stage.iterdir()))
        except FileNotFoundError:
            pass



body = bytearray(8*PART)
with ExitStack() as stack:
    paths = {}
    for method in methods:
        assert put(method, bytes(body)) == 200
        env["RFF_BATCH_READ"] = str(int(method=="bulk"))
        env["RUSTFS_FUSE_LAB_COPY"] = "w17-"+("dsync" if method=="bulk" else method)
        if cross:
            env["RFF_BATCH_READ"] = "1" if method=="bulk" else method
            env["RUSTFS_FUSE_LAB_COPY"] = "w17-dsync"
        elif method in ("wide","whole"):
            env["RFF_BATCH_READ"]="wide"
            env["RUSTFS_FUSE_LAB_COPY"]="w17-dsync" if method=="wide" else "w17-put"
        mount, stage, proc = stack.enter_context(session(binary=BASE if method=="base" else "/client"))
        paths[method] = mount/method,stage,proc
    sleep(.1)
    for rep in range(33 if full else 1):
        offset = rep%8*PART + rep*7919 + 42
        body[offset] = 120
        order = list(permutations(methods))[(rep+3*number)%6 if full else 0]
        if cross:
            shift = (rep+2*number)%4
            order = [methods[(i+shift)%4] for i in (0,1,3,2)]
        elif bulk:
            shift = (rep+2*number)%len(methods)
            order = methods[shift:]+methods[:shift]
        for method in order:
            path,stage,proc = paths[method]
            peak = [0]
            stop = threading.Event()
            monitor = threading.Thread(target=sample,args=(stage,stop,peak),daemon=True)
            monitor.start()
            events.seek(0,2)
            print("ready",flush=True)
            assert input() == "go"
            start = clock()
            fd = os.open(path,os.O_RDWR)
            opened = clock()
            try:
                assert os.pwrite(fd,b"x",offset) == 1
                written = clock()
                os.fsync(fd)
                synced = clock()
            finally:
                os.close(fd)
            end = clock()
            print("done",flush=True)
            assert input() == "check"
            stop.set()
            monitor.join()
            rss = int(Path(f"/proc/{proc.pid}/status").read_text().split("VmHWM:")[1].split()[0])
            assert peak[0] >= len(body) and rss>0
            traffic = collect()
            assert traffic["download"] == len(body), traffic
            assert traffic["upload"] == (5<<20 if method in ("dsync","bulk","wide","read16","parallel") else len(body)), traffic
            assert traffic["copied"] + traffic["upload"] == len(body)
            assert read(method) == body
            check_pending()
            print(json.dumps(dict(run=bucket,route=os.environ["BENCH_ROUTE"],rep=rep,variant=method,
                                  offset=offset,rss_kib=rss,stage_bytes=peak[0],ns=end-start,open_ns=opened-start,write_ns=written-opened,
                                  sync_ns=synced-written,close_ns=end-synced,**traffic)),flush=True)
