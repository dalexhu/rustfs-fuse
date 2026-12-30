"""Time only the conditional replacement. Seed, readback and conflict are outside."""
from base64 import b64encode
from hashlib import sha256
import json
import sys
from time import monotonic_ns

from write_contract import bucket, client, read, put

route, number = sys.argv[1:]
assert __debug__ and route in ("N1", "A")
key = "probe"
seed = b"a"*(4096 if route=="N1" else 1<<20)
body = b"" if route=="N1" else b"x"+seed[1:]
checksum = b64encode(sha256(body).digest()).decode()
methods = ("default","sha256")
for rep in range(33):
    for method in (methods if (rep+int(number))%2 else methods[::-1]):
        tag = client.put_object(Bucket=bucket, Key=key, Body=seed)["ETag"]
        args = {"ChecksumSHA256":checksum} if method=="sha256" else {}
        print("ready",flush=True)
        assert input()=="go"
        start = monotonic_ns()
        response = client.put_object(Bucket=bucket,Key=key,Body=body,IfMatch=tag,**args)
        elapsed = monotonic_ns()-start
        print("done",flush=True)
        assert input()=="check"
        assert response["ResponseMetadata"]["HTTPStatusCode"]==200
        assert response["ETag"]!=tag and read(key)==body
        print(json.dumps(dict(run=bucket,route=route,rep=rep,variant=method,
                              ns=elapsed,size=len(body))),flush=True)
assert put(key,b"stale",IfMatch=tag)==412 and read(key)==body
