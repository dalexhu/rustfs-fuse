"""Read only the per-node counters of this invocation's disposable cluster."""
from contextlib import ExitStack
import json
import re
import subprocess as sp
import sys
from time import perf_counter_ns, sleep

if not __debug__:
    raise SystemExit("assertions required")
run, route, gateway, mode, number, *command = sys.argv[1:]
assert re.fullmatch(r"rff-[0-9a-f]{16}", run)
assert route in ("N1", "A", "proxy") and mode in ("full", "smoke")
assert number in ("1", "2")
nodes = [gateway] if route == "N1" else [f"{run}-{i}" for i in range(1,5)]
for n in nodes:
    assert sp.check_output(["docker","inspect","-f",'{{index .Config.Labels "rff.run"}}',n],text=True).strip() == run

def line(proc):
    text = proc.stdout.readline()
    assert text, "worker or sampler exited early"
    return text.strip()


def signal(proc, value):
    proc.stdin.write(value+"\n")
    proc.stdin.flush()


def read(procs):
    for p in procs:
        signal(p, "sample")
    samples = []
    for p in procs:
        values = {}
        while (s := line(p)) != "END":
            if s.startswith("usage_usec "):
                values["cpu_us"] = int(s.split()[1])
            if s.startswith("lo:" if route == "N1" else "eth0:"):
                fields = s.split(":")[1].split()
                values.update(rx=int(fields[0]), tx=int(fields[8]))
        assert len(values) == 3, values.keys()
        samples.append(values)
    return samples


def loop(monitors, worker):
    total = 4*(33 if mode == "full" else 1)
    for i in range(total):
        assert line(worker) == "ready"
        if i == 0:
            read(monitors)
            sleep(.25)
        start = perf_counter_ns()
        before = read(monitors)
        signal(worker, "go")
        assert line(worker) == "done"
        after = read(monitors)
        interval = perf_counter_ns()-start
        signal(worker, "check")
        row = json.loads(line(worker))
        delta = [{k:b[k]-a[k] for k in a} for a,b in zip(before,after)]
        assert all(x>=0 for d in delta for x in d.values())
        print(json.dumps(dict(**row, nodes=delta, span=interval, round=int(number)),
                         separators=(",",":")), flush=True)
    assert worker.wait(timeout=60) == 0


with ExitStack() as stack:
    def start(cmd):
        p = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, text=True)
        stack.enter_context(p)
        stack.callback(p.kill)
        return p

    shell = "while read x; do cat /sys/fs/cgroup/cpu.stat /proc/net/dev; echo END; done"
    monitors = [start(["docker","exec","-i",n,"sh","-ec",shell]) for n in nodes]
    loop(monitors, start(command))
