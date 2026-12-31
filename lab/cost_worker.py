"""Conditional PUT with clocks for matching syscall intervals in the same Linux VM."""
import json
import os
import sys
from time import monotonic_ns, time_ns

from write_contract import bucket, client, read, put

route, number=sys.argv[1:]
assert __debug__ and route in ("N1","A","B")
mib=int(os.getenv("RFF_PAYLOAD_MIB","1"))
assert mib==1 or (mib==8 and route in ("A","B"))
seed=b"a"*(4096 if route=="N1" else mib<<20)
body=b"" if route=="N1" else b"x"+seed[1:]
for mode in (("control","trace") if number=="1" else ("trace","control")):
    for rep in range(33):
        tag=client.put_object(Bucket=bucket,Key="probe",Body=seed)["ETag"]
        print("ready",flush=True)
        assert input()=="go"
        start=time_ns()
        origin=monotonic_ns()
        response=client.put_object(Bucket=bucket,Key="probe",Body=body,IfMatch=tag)
        elapsed=monotonic_ns()-origin
        end=time_ns()
        print("done",flush=True)
        assert input()=="check"
        assert response["ResponseMetadata"]["HTTPStatusCode"]==200 and response["ETag"]!=tag
        assert read("probe")==body
        print(json.dumps(dict(run=bucket,route=route,rep=rep,mode=mode,ns=elapsed,
                              start=start,end=end,size=len(body))),flush=True)
assert put("probe",b"stale",IfMatch=tag)==412 and read("probe")==body
