"""Conditional multipart copy, S3 only. Run via w17.sh on new disposable buckets."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from itertools import combinations
from threading import Barrier
from collections import Counter
import json
import os
import time

from botocore.exceptions import ClientError
from write_contract import bucket, connect

if not __debug__ or not os.getuid() or not bucket.startswith("rff-"):
    raise SystemExit("W17 requires an isolated unprivileged worker with assertions")
layout = os.environ["RFF_LAYOUT"]
assert layout in ("single", "D1")
routes = "ABCD" if layout == "D1" else "S"
nodes = {r: connect("WRITER", None if r == "S" else r) for r in routes}
first, last = nodes[routes[0]], nodes[routes[-1]]
part = 8 << 20
small = b"a" * part + b"tail"
large = b"".join(bytes([i]) * part for i in range(8))


def emit(case, **fields):
    print(json.dumps(dict(run=bucket, layout=layout, case=case, **fields),
                     separators=(",", ":")), flush=True)


def args(key):
    return dict(Bucket=bucket, Key=key)


def pending():
    page = first.list_multipart_uploads(Bucket=bucket)
    assert not page["IsTruncated"]
    return {(u["Key"], u["UploadId"]) for u in page.get("Uploads", [])}


def check_empty():
    assert not pending(), "incomplete uploads remain"


def abort(node, key, uid):
    # Only the ID returned for this key and still listed in our own bucket.
    if (key, uid) in pending():
        result = node.abort_multipart_upload(**args(key), UploadId=uid)
        assert result["ResponseMetadata"]["HTTPStatusCode"] == 204
        return 1
    return 0


@contextmanager
def upload(node, key):
    uid = node.create_multipart_upload(**args(key))["UploadId"]
    try:
        yield uid
    finally:
        abort(node, key, uid)


def checked(fn, **kw):
    try:
        r = fn(**kw)
    except ClientError as err:
        r = err.response
    code = r["ResponseMetadata"]["HTTPStatusCode"]
    error = r.get("Error", {}).get("Code")
    tag = r.get("CopyPartResult", r).get("ETag")
    return [code, error, tag]


def copy(node, key, uid, tag, i=1, end=part-1):
    return checked(node.upload_part_copy, **args(key), UploadId=uid, PartNumber=i,
                   CopySource=args(key), CopySourceIfMatch=tag, CopySourceRange=f"bytes={(i-1)*part}-{end}")


def send(node, key, uid, body, i=2):
    return checked(node.upload_part, **args(key), UploadId=uid, PartNumber=i, Body=body)


def finish(node, key, uid, tag, parts):
    items = [dict(PartNumber=i+1, ETag=t) for i, t in enumerate(parts)]
    return checked(node.complete_multipart_upload, **args(key), UploadId=uid, IfMatch=tag,
                   MultipartUpload={"Parts": items})


def tag_of(reply):
    assert reply[0] == 200 and not reply[1] and reply[2], reply
    return reply[2]


def put(node, key, data):
    return node.put_object(**args(key), Body=data)["ETag"]


def verify(key, tag, expected):
    def observe(node):
        h = node.head_object(**args(key))
        g = node.get_object(**args(key))
        data = g["Body"].read()
        assert h["ETag"] == g["ETag"] == tag and h["ContentLength"] == len(data)
        assert data == expected
        return sha256(data).hexdigest()

    with ThreadPoolExecutor(len(nodes)) as pool:
        reads = list(pool.map(observe, nodes.values()))
    assert first.delete_object(**args(key), IfMatch=tag)["ResponseMetadata"]["HTTPStatusCode"] == 204
    check_empty()
    return reads


def conditions():
    for mode in ("source", "target", "invalid", "tail"):
        key = "probe-" + mode
        data = small if mode != "tail" else small[:part] + b"b" * part + small[part:]
        tag = put(first, key, data)
        expected = data
        with upload(first, key) as uid:
            old = tag
            if mode == "source":
                expected = b"x" + small[1:]
                tag = put(last, key, expected)
            a = copy(first, key, uid, old)
            if mode == "source":
                reply = a
                assert a[:2] == [412, "PreconditionFailed"], a
            else:
                bits = [tag_of(a), tag_of(send(first, key, uid, b"new" if mode != "tail" else b"y"*part))]
                if mode == "target":
                    expected = b"other"
                    tag = put(last, key, expected)
                elif mode == "invalid":
                    bits[1] = bits[0]
                else:
                    bits.append(tag_of(copy(last, key, uid, tag, 3, len(data)-1)))
                reply = finish(first, key, uid, old, bits)
                if mode == "tail":
                    tag = tag_of(reply)
                    expected = data[:part] + b"y"*part + data[2*part:]
                else:
                    assert reply[:2] == ([412, "PreconditionFailed"] if mode == "target"
                                         else [400, "InvalidPart"]), reply
            outstanding = int((key, uid) in pending())
        emit(mode, reply=reply, outstanding=outstanding, reads=verify(key, tag, expected))


def races():
    pairs = list(combinations(routes, 2)) if layout == "D1" else [("S", "S")]
    for a, b in pairs:
        for direction in (0, 1):
            x, y = (a, b) if direction == 0 else (b, a)
            for mode in ("MP", "MM"):
                key = f"race-{x}{y}-{mode}-{direction}"
                tag = put(first, key, small)
                gate = Barrier(2, timeout=30)
                bodies = [small[:part] + b"edit", b"external" if mode == "MP" else small[:part] + b"save"]

                def contender(idx):
                    node = nodes[(x, y)[idx]]
                    if mode[idx] == "P":
                        gate.wait()
                        return checked(node.put_object, **args(key), Body=bodies[idx], IfMatch=tag)
                    with upload(node, key) as uid:
                        bits = [tag_of(copy(node, key, uid, tag)),
                                tag_of(send(node, key, uid, bodies[idx][part:]))]
                        gate.wait()
                        return finish(node, key, uid, tag, bits)

                with ThreadPoolExecutor(2) as pool:
                    replies = list(pool.map(contender, (0, 1)))
                codes = [r[0] for r in replies]
                assert sorted(codes) in ([200, 412], [200, 409]), codes
                win = codes.index(200)
                reads = verify(key, tag_of(replies[win]), bodies[win])
                emit("race", order=x+y, direction=direction, mode=mode, replies=replies, reads=reads)


def bench():
    key = "bench"
    tag = put(first, key, large)
    expected = bytearray(large)
    calls = Counter()

    def count(request, event_name, **_):
        calls[event_name.split(".")[-1]] += 1
        bounds = request.headers.get("x-amz-copy-source-range")
        if bounds:
            lo, hi = map(int, bounds.decode().split("=")[1].split("-"))
            calls["copied"] += hi - lo + 1
        elif request.method == "PUT":
            calls["upload"] += int(request.headers["Content-Length"])

    first.meta.events.register("before-send.s3", count)
    for rep in range(33):
        for index, mode in enumerate(("put", "copy") if rep % 2 == 0 else ("copy", "put")):
            pos = (rep * 7919 + 42) % part + (rep % 8) * part
            calls.clear()
            start = time.perf_counter_ns()
            data = bytearray(first.get_object(**args(key), IfMatch=tag)["Body"].read())
            data[pos] ^= 255
            dirty = pos // part
            if mode == "copy":
                uid = first.create_multipart_upload(**args(key))["UploadId"]
                try:
                    bits = []
                    for i in range(8):
                        if i == dirty:
                            reply = send(first, key, uid, bytes(data[i*part:(i+1)*part]), i+1)
                        else:
                            reply = copy(first, key, uid, tag, i+1, (i+1)*part-1)
                        bits.append(tag_of(reply))
                    tag = tag_of(finish(first, key, uid, tag, bits))
                except Exception:
                    abort(first, key, uid)
                    raise
            else:
                tag = first.put_object(**args(key), Body=bytes(data), IfMatch=tag)["ETag"]
            elapsed = time.perf_counter_ns()-start
            sent = dict(calls)
            expected[pos] ^= 255
            actual = last.get_object(**args(key))["Body"].read()
            assert data == expected == actual
            check_empty()
            emit("bench", rep=rep, index=index, mode=mode, ns=elapsed, offset=pos,
                 sha256=sha256(actual).hexdigest(), download=len(data), sent=sent)
    verify(key, tag, large)


if __name__ == "__main__":
    check_empty()
    mode = os.environ["W17_MODE"]
    if mode in ("probe", "all"):
        conditions()
        races()
        from w17_faults import inject
        inject()
    if mode in ("bench", "all"):
        bench()
    check_empty()
    emit("clean", pending=0)
