"""Read only the per-node counters of this invocation's disposable cluster."""
from contextlib import ExitStack
import json
import os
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
cycle = os.getenv("FUSE_CYCLE") == "1"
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
        values = dict(rbytes=0,wbytes=0) if cycle else {}
        while (s := line(p)) != "END":
            if cycle and "rbytes=" in s:
                counters = dict(item.split("=") for item in s.split()[1:] if "=" in item)
                for key in ("rbytes","wbytes"):
                    values[key] += int(counters[key])
            if s.startswith("usage_usec "):
                values["cpu_us"] = int(s.split()[1])
            if s.startswith("lo:" if route == "N1" else "eth0:"):
                fields = s.split(":")[1].split()
                values.update(rx=int(fields[0]), tx=int(fields[8]))
        assert len(values) == (5 if cycle else 3), values.keys()
        samples.append(values)
    return samples


def stages():
    # Collect only stage counters. Never export bucket names, headers or paths.
    sleep(1.4)
    result = []
    for node in nodes:
        data = sp.check_output(["docker", "exec", node, "sh", "-ec", "if test -f /tmp/rff-stages.log; then cat /tmp/rff-stages.log; fi"], text=True)
        counts = {}
        for line in data.splitlines():
            fields = dict(x.split("=", 1) for x in line.split("\t"))
            assert fields["sample_rate"] == "1"
            for entry in fields["stages"].split(";"):
                if not entry:
                    continue
                path, name, _, _, count, ns = entry.split("|")
                if path == "put" and re.fullmatch("[a-z0-9_]+", name):
                    old = counts.get(name, [0, 0])
                    counts[name] = [old[0]+int(count), old[1]+int(ns)]
        result.append(counts)
    return result


def delta_stages(before, after):
    return [{k: [v[0]-a.get(k,[0,0])[0], v[1]-a.get(k,[0,0])[1]]
             for k, v in b.items() if a.get(k) != v} for a,b in zip(before, after)]


def loop(monitors, worker):
    sweep = os.getenv("SERVER_SWEEP") == "1"
    count = 33 if mode == "full" else 1
    assert not (cycle and sweep)
    total = ((3 if mode=="full" else 2) if cycle else 6 if sweep else 4)*count
    if cycle and os.getenv("W17_SMART") in ("7","9"):
        total += count
    if cycle and os.getenv("W17_SMART") in ("reuse","park","aligned","slots","tail","interior"):
        total = 2*count
    if os.getenv("RFF_STORAGE")=="1":
        assert cycle and mode=="full"
        total=2*count
    for i in range(total):
        assert line(worker) == "ready"
        if i == 0:
            read(monitors)
            sleep(.25)
        if sweep and i % count == 0:
            baseline = stages()
        start = perf_counter_ns()
        before = read(monitors)
        signal(worker, "go")
        assert line(worker) == "done"
        after = read(monitors)
        interval = perf_counter_ns()-start
        signal(worker, "check")
        row = json.loads(line(worker))
        if sweep and (i+1) % count == 0:
            row["stages"] = delta_stages(baseline, stages())
            signal(worker, "next")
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
    if cycle:
        shell = shell.replace("cpu.stat ", "cpu.stat /sys/fs/cgroup/io.stat ")
    monitors = [start(["docker","exec","-i",n,"sh","-ec",shell]) for n in nodes]
    loop(monitors, start(command))
