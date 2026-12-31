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
aligned = os.getenv("W17_SMART")=="aligned"
interior = os.getenv("W17_SMART")=="interior"
tail = os.getenv("W17_SMART")=="tail"
slots = os.getenv("W17_SMART")=="slots"
park = interior or tail or slots or aligned or os.getenv("W17_SMART")=="park"
reuse = park or os.getenv("W17_SMART")=="reuse"
if reuse:
    assert full
    methods = ("park","aligned") if aligned else ("reuse","park") if park else ("bulk","reuse")
if interior:
    methods=("park","interior")
if tail:
    methods = ("park","tail")
if slots:
    methods = ("park","slots")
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
        if cross or reuse:
            env["RFF_BATCH_READ"] = "1" if method=="bulk" else method
            env["RUSTFS_FUSE_LAB_COPY"] = "w17-dsync"
        elif method in ("wide","whole"):
            env["RFF_BATCH_READ"]="wide"
            env["RUSTFS_FUSE_LAB_COPY"]="w17-dsync" if method=="wide" else "w17-put"
        if interior:
            env.update(RFF_BATCH_READ="park",RFF_ALIGN_PART="interior" if method=="interior" else "5")
        if tail:
            env.update(RFF_BATCH_READ="park",RFF_ALIGN_PART="tail" if method=="tail" else "5")
        if slots:
            env.update(RFF_BATCH_READ="park",RFF_COPY_FIRST=str(int(method=="slots")))
        if aligned:
            env.update(RFF_BATCH_READ="park",RFF_ALIGN_PART="8" if method=="aligned" else "5")
        mount, stage, proc = stack.enter_context(session(binary=BASE if method=="base" else "/client"))
        paths[method] = mount/method,stage,proc
    sleep(.1)
    for rep in range(33 if full else 1):
        offset = rep%8*PART + rep*7919 + 42
        if tail:
            offset = len(body)-(5<<20)+(rep*162731)%(5<<20)
        if interior:
            from interior import location
            offset=location(rep)
        body[offset] = 120
        order = list(permutations(methods))[(rep+3*number)%6 if full and not reuse else 0]
        if reuse:
            order = methods if (rep+number)%2 else methods[::-1]
        elif cross:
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
            hit = method in ("reuse","park","aligned","slots","tail","interior") and rep>0
            traffic = collect(expect_probe=hit, measure_parts=slots or tail or interior)
            assert traffic["download"] == (0 if hit else len(body)), traffic
            assert traffic["upload"] == (PART if method=="aligned" else 5<<20 if method in ("dsync","bulk","wide","read16","parallel","reuse","park","slots","tail","interior") else len(body)), traffic
            if interior:
                boundary=offset+1
                if method=="interior":
                    boundary=((boundary+(1<<20)-1)>>20)<<20
                assert traffic["bounds"]==[[0,boundary-(5<<20)],[boundary,len(body)]]
            assert traffic["copied"] + traffic["upload"] == len(body)
            assert read(method) == body
            check_pending()
            print(json.dumps(dict(run=bucket,route=os.environ["BENCH_ROUTE"],rep=rep,variant=method,
                                  offset=offset,rss_kib=rss,stage_bytes=peak[0],ns=end-start,open_ns=opened-start,write_ns=written-opened,
                                  sync_ns=synced-written,close_ns=end-synced,**traffic)),flush=True)

    if reuse:
        import errno
        from rust_editor import fails
        candidate = methods[-1]
        path = paths[candidate][0]
        assert put(candidate, b"z"*len(body)) == 200
        fails(errno.ESTALE, lambda: os.open(path,os.O_RDWR))
        assert read(candidate)==b"z"*len(body)

if reuse:
    assert put("no-reuse", bytes(body)) == 200
    env["RFF_BATCH_READ"]="park" if aligned or slots or tail or interior else candidate
    with session() as (mnt, stage, _):
        path = mnt/"no-reuse"
        with path.open("r+b",buffering=0) as file:
            assert file.write(b"y")==1
            os.fsync(file)
        fails(errno.EACCES, lambda: os.open(path,os.O_RDONLY))
        assert not list(stage.glob("*.data"))
        assert read("no-reuse")==b"y"+body[1:]

if park:
    # Exercise closed-stage eviction and invalidation without remote writes.
    for key in ("first","second"):
        assert put(key,bytes(body))==200
    with session() as (mnt,stage,_):
        for key in ("first","second","first"):
            with (mnt/key).open("rb",buffering=0) as file:
                assert file.read(8)==body[:8]
            sleep(.05)
            cached, = stage.glob("*.data")
            assert cached.stat().st_size==len(body)
        with cached.open("r+b") as file:
            file.truncate(4096)
        fails(errno.EIO,lambda:(mnt/"first").read_bytes())
        assert not list(stage.glob("*.data"))
        assert (mnt/"first").read_bytes()==body
        (mnt/"first").write_bytes(b"short")
        assert read("first")==b"short"
