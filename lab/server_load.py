"""Generate one commit at a time. Only the parent samples the RustFS nodes."""
import json
import os
from time import perf_counter_ns as clock
from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from w17 import (args, abort, bucket, check_empty, checked, finish, first, last,
                 large, layout, part, put, send, tag_of, connect)

if not __debug__ or os.getuid() == 0:
    raise SystemExit("isolated unprivileged lab only")


def measured(fn, *a, **kw):
    start = clock()
    result = fn(*a, **kw)
    return result, clock()-start


def spans(dirty, compact):
    if not compact:
        return [(part*i, part*(i+1), i == dirty) for i in range(8)]
    start = part*dirty
    end = start + (5 << 20)
    def clean(lo, hi):
        if lo == hi:
            return []
        count = (hi-lo+(24<<20)-1)//(24<<20)
        edges = [lo+(hi-lo)*i//count for i in range(count+1)]
        return [(a,b,False) for a,b in zip(edges, edges[1:])]
    return clean(0,start)+[(start,end,True)]+clean(end,len(large))


def replace(node, key, base, data, dirty, width=4, compact=False):
    ranges = spans(dirty, compact)
    result, create = measured(node.create_multipart_upload, **args(key),
                              ContentType="application/octet-stream")
    uid = result["UploadId"]
    try:
        def transfer(i):
            lo, hi, upload = ranges[i]
            if upload:
                r, t = measured(send, node, key, uid, data[lo:hi], i+1)
            else:
                r, t = measured(checked, node.upload_part_copy, **args(key), UploadId=uid,
                                PartNumber=i+1, CopySource=args(key), CopySourceIfMatch=base,
                                CopySourceRange=f"bytes={lo}-{hi-1}")
            return tag_of(r), t

        start = clock()
        parts = []
        with ThreadPoolExecutor(width) as pool:
            for i in range(0, len(ranges), width):
                parts.extend(pool.map(transfer, range(i, min(i+width,len(ranges)))))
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
    if os.getenv("SERVER_SWEEP") == "1":
        widths = [0, 1, 2, 4, 8, -1]
        if os.environ["SERVER_ROUND"] == "2":
            widths.reverse()
        for mode in widths:
            width = 4 if mode == -1 else mode
            key = "bench"
            base = put(first, key, large)
            model = bytearray(large)
            op = "compact" if mode == -1 else "copy" if width else "put"
            for rep in range(count):
                dirty = rep % 8
                model[part*dirty + 17 + rep] ^= 1
                data = bytes(model)
                print("ready", flush=True)
                assert input() == "go"
                start = clock()
                if width:
                    tag, extra = replace(node, key, base, data, dirty, width, mode == -1)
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
                base = tag
                print(json.dumps(dict(run=bucket, route=route, rep=rep, op=op, width=width,
                                      ns=elapsed, **extra)), flush=True)
            assert input() == "next"
            assert first.delete_object(**args(key), IfMatch=base)["ResponseMetadata"]["HTTPStatusCode"] == 204
        return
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
