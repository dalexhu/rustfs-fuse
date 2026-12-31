"""Run in a networkless sidecar sharing only the fresh RustFS PID namespace."""
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

server = Path("/proc/1")
assert __debug__ and server.joinpath("comm").read_text().strip()=="rustfs"
device = sys.argv[1].split(":")
roles=len(sys.argv)>2
dispatch=roles and sys.argv[2]=="dispatch"
trace = None


def attached():
    return int(re.search(r"^TracerPid:\s*(\d+)",(server/"status").read_text(),re.M)[1])


def switch(enabled):
    global trace
    if enabled:
        assert not attached() and trace is None
        trace = subprocess.Popen(["strace",*(["-y"] if roles else []),"-ff","-qq","-ttt","-T","-e","signal=none",
                                  "-e","trace=fsync,fdatasync,syncfs,msync"+(",openat" if dispatch else ""),"-o","/tmp/barrier","-p","1"])
    elif trace:
        trace.terminate()
        trace.wait(timeout=10)
        trace = None
    for _ in range(100):
        if bool(attached())==enabled:
            return
        time.sleep(.02)
    raise RuntimeError("unexpected trace state")


def snapshot():
    tasks = {}
    for path in (server/"task").iterdir():
        try:
            tasks[path.name]=list(map(int,(path/"schedstat").read_text().split()))
        except (FileNotFoundError,ProcessLookupError):
            pass
    assert tasks
    row, = [s.split() for s in Path("/proc/diskstats").read_text().splitlines()
            if s.split()[:2]==device]
    fields=list(map(int,row[3:]))
    assert len(fields)>=17
    cpu=list(map(int,Path("/proc/stat").read_text().splitlines()[0].split()[1:]))
    return tasks, dict(writes=fields[4],write_ms=fields[7],busy_ms=fields[9],
                       weighted_ms=fields[10],flushes=fields[15],flush_ms=fields[16],
                       steal=cpu[7],iowait=cpu[4],ticks=sum(cpu[:8])),time.monotonic_ns()


def barriers():
    # Only emit timing and syscall names. Never log object payloads or descriptors.
    intervals=[]
    for path in Path("/tmp").glob("barrier.*"):
        for line in path.read_text().splitlines():
            if dispatch and " openat(" in line:
                from sync_role import creation
                label=creation(line)
                if label:
                    m=re.fullmatch(r"(\d+\.\d+) openat\(.*\)\s+= \d+.* <(\d+\.\d+)>",line)
                    assert m, "invalid creation interval"
                    intervals.append([int(Decimal(m[1])*10**6),int(Decimal(m[2])*10**6),"open",label])
                continue
            if not re.search(r"(?:fsync|fdatasync|syncfs|msync)\(",line):
                continue
            m=re.fullmatch(r"(\d+\.\d+) (fsync|fdatasync|syncfs|msync)\(.*\)\s+= 0 <(\d+\.\d+)>",line)
            assert m, "incomplete or failed sync"
            intervals.append([int(Decimal(m[1])*10**6),int(Decimal(m[3])*10**6),m[2]])
            if roles:
                from sync_role import classify
                intervals[-1].append(classify(line,detail=sys.argv[2] in ("meta","dispatch")))
    return intervals


for cmd in sys.stdin:
    cmd=cmd.strip()
    if cmd in ("control","trace"):
        switch(cmd=="trace")
        print("ok",flush=True)
    elif cmd=="start":
        tasks,before,start=snapshot()
        print("ok",flush=True)
    elif cmd=="end":
        current,after,end=snapshot()
        keys=tasks.keys() & current.keys()
        delta={k:after[k]-v for k,v in before.items()}
        stats=[sum(current[k][i]-tasks[k][i] for k in keys) for i in range(3)]
        assert keys and min(stats)>=0
        # Quiet reference of similar duration while the client is paused.
        sample=dict(runtime=stats[0],wait=stats[1],slices=stats[2],
                    churn=len(tasks.keys() ^ current.keys()),span=end-start,vm=delta)
        _,quiet,t=snapshot()
        time.sleep(min((end-start)/1e9,.5))
        _,stop,u=snapshot()
        sample["idle"]={k:stop[k]-v for k,v in quiet.items()}
        sample["idle_ns"]=u-t
        print(json.dumps(sample),flush=True)
    elif cmd=="finish":
        switch(False)
        print(json.dumps(barriers()),flush=True)
        break
    else:
        raise ValueError(cmd)
