"""Generate one commit at a time. Only the parent samples the RustFS nodes."""
import json
import os
from time import perf_counter_ns as clock
from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from w17 import (args, abort, bucket, check_empty, copy, finish, first, last,
                 large, layout, part, put, send, tag_of, connect)

if not __debug__ or os.getuid() == 0:
    raise SystemExit("isolated unprivileged lab only")


def measured(fn, *a, **kw):
    start = clock()
    result = fn(*a, **kw)
    return result, clock()-start


def replace(node, key, base, data, dirty):
    result, create = measured(node.create_multipart_upload, **args(key),
                              ContentType="application/octet-stream")
    uid = result["UploadId"]
    try:
        def transfer(i):
            if i == dirty:
                r, t = measured(send, node, key, uid, data[i*part:(i+1)*part], i+1)
            else:
                r, t = measured(copy, node, key, uid, base, i+1, (i+1)*part-1)
            return tag_of(r), t

        start = clock()
        parts = []
        with ThreadPoolExecutor(4) as pool:
            for i in (0, 4):
                parts.extend(pool.map(transfer, range(i, i+4)))
        wall = clock()-start
        tags, times = zip(*parts)
        r, done = measured(finish, node, key, uid, base, tags)
        return tag_of(r), dict(create=create, parts=wall, complete=done, times=times)
    except Exception:
        abort(node, key, uid)
        raise


def run():
    route = os.environ["SERVER_ROUTE"]
    node = first if route != "proxy" else connect("WRITER", "proxy")
    assert (route == "N1") == (layout == "single")
    count = 33 if os.environ["SERVER_MODE"] == "full" else 1
    for rep in range(count):
        dirty = rep % 8
        pos = part*dirty + 17
        modified = bytearray(large)
        modified[pos] ^= 1
        modified = bytes(modified)
        for op in list(permutations(("empty", "small", "put", "copy")))[(rep+int(os.environ["SERVER_ROUND"])*7)%24]:
            data = {"empty": b"", "small": b"s"*4096, "put": modified, "copy": modified}[op]
            key = "bench"
            base = put(first, key, large if op in ("put","copy") else b"a"*4096)
            print("ready", flush=True)
            assert input() == "go"
            start = clock()
            if op == "copy":
                tag, extra = replace(node, key, base, data, dirty)
            else:
                tag = node.put_object(**args(key), IfMatch=base, Body=data,
                                      ContentType="application/octet-stream")["ETag"]
                extra = {}
            elapsed = clock()-start
            print("done", flush=True)
            assert input() == "check"
            readback = last.get_object(**args(key), IfMatch=tag)
            assert readback["Body"].read() == data
            check_empty()
            assert first.delete_object(**args(key), IfMatch=tag)["ResponseMetadata"]["HTTPStatusCode"] == 204
            print(json.dumps(dict(run=bucket, route=route, rep=rep, op=op, ns=elapsed, **extra)), flush=True)


if __name__ == "__main__":
    run()
