"""Coordinate only the labeled RustFS nodes created for this run."""
from contextlib import ExitStack
import json
import os
import re
import subprocess as sp
import sys

run,route,gateway,number,*command=sys.argv[1:]
assert __debug__ and re.fullmatch(r"rff-[0-9a-f]{16}",run)
assert route in ("N1","A","B") and number in ("1","2")
nodes=[gateway] if route=="N1" else [f"{run}-{i}" for i in range(1,5)]


def ask(procs,cmd):
    for p in procs:
        print(cmd,file=p.stdin,flush=True)
    lines=[p.stdout.readline().strip() for p in procs]
    assert all(lines), "sampler or worker ended early"
    return lines


def barrier(procs,cmd):
    assert ask(procs,cmd)==["ok"]*len(procs)


def counters(procs):
    return [list(map(int,r.split())) for r in ask(procs,"sample")]


with ExitStack() as stack:
    def start(cmd):
        p=sp.Popen(cmd,stdin=sp.PIPE,stdout=sp.PIPE,text=True)
        stack.enter_context(p)
        stack.callback(p.kill)
        return p

    roles=os.getenv("RFF_ROLES") in ("1","meta","dispatch")
    monitors=[]
    probes=[]
    device=None
    for node in nodes:
        label=sp.check_output(["docker","inspect","-f",'{{index .Config.Labels "rff.run"}}',node],text=True)
        assert label.strip()==run
        devices=sp.check_output(["docker","exec",node,"cat","/sys/fs/cgroup/io.stat"],text=True)
        disk, = [s.split()[0] for s in devices.splitlines() if s.strip()]
        assert re.fullmatch(r"\d+:\d+",disk) and device in (None,disk)
        device=disk
        shell="""while read x; do awk '/^throttled_usec /{t=$2}
            /wbytes=/{for(i=2;i<=NF;i++) {split($i,a,"="); if(a[1]=="wbytes") w+=a[2]; if(a[1]=="wios") n+=a[2]}}
            END{print t+0,w+0,n+0}' /sys/fs/cgroup/cpu.stat /sys/fs/cgroup/io.stat; done"""
        monitors.append(start(["docker","exec","-i",node,"sh","-ec",shell]))
        probes.append(start(["docker","run","--rm","-i","--label",f"rff.run={run}",
                             "--network","none","--pid","container:"+node,"--user","10001:10001",
                             "--tmpfs","/tmp:rw,size=32m","-v",os.getcwd()+"/cost_node.py:/probe.py:ro",
                             *(["-v",os.getcwd()+"/sync_role.py:/sync_role.py:ro"] if roles else []),
                             "local/rff-editor:dev","python3","-Bu","/probe.py",disk,*([os.environ["RFF_ROLES"]] if roles else [])]))
    worker=start(command)
    rows=[]
    for mode in (("control","trace") if number=="1" else ("trace","control")):
        barrier(probes,mode)
        for rep in range(33):
            assert worker.stdout.readline().strip()=="ready"
            before=counters(monitors)
            barrier(probes,"start")
            assert ask([worker],"go")==["done"]
            samples=list(map(json.loads,ask(probes,"end")))
            after=counters(monitors)
            row=json.loads(ask([worker],"check")[0])
            assert row["mode"]==mode and row["rep"]==rep
            vm=samples[0]["vm"]
            idle=samples[0]["idle"]
            idle_ns=samples[0]["idle_ns"]
            for sample,a,b in zip(samples,before,after,strict=True):
                for k in ("vm","idle","idle_ns"):
                    sample.pop(k)
                sample["throttle_us"],sample["wbytes"],sample["wios"]=[j-i for i,j in zip(a,b,strict=True)]
            rows.append(dict(**row,nodes=samples,vm=vm,idle=idle,idle_ns=idle_ns,device=device,round=int(number)))
    assert worker.wait(timeout=30)==0
    events=list(map(json.loads,ask(probes,"finish")))
    for probe in probes:
        assert probe.wait(timeout=15)==0
    for row in rows:
        t0=row.pop("start")//1000
        t1=row.pop("end")//1000
        assert abs(t1-t0-row["ns"]/1000)<1000
        for node,spans in zip(row["nodes"],events,strict=True):
            if os.getenv("RFF_ROLES")=="dispatch":
                node["create"]=sorted([start-t0,min(t1,start+duration)-t0,role]
                                      for start,duration,kind,role in spans
                                      if kind=="open" and t0<=start<t1)
                spans=[item for item in spans if item[2]!="open"]
            node["sync"]=[[max(0,start-t0),min(t1,start+duration)-t0,kind]
                          for start,duration,kind,*_ in spans if start<t1 and start+duration>t0]
            if roles:
                node["roles"]=[role for start,duration,_,role in spans if start<t1 and start+duration>t0]
        print(json.dumps(row,separators=(",",":")))
