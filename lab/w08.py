"""S3-only cross-node tests. Run under cluster.sh, never on an existing bucket."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import combinations, product
import json
import os
from threading import Barrier
import time

from botocore.exceptions import ClientError
from write_contract import bucket, connect

if not __debug__ or os.environ.get("RFF_LAYOUT") != "D1":
    raise SystemExit("D1 lab and Python assertions required")
nodes = {name: connect("WRITER", name) for name in "ABCD"}


def call(fn, **args):
    try:
        r = fn(Bucket=bucket, **args)
    except ClientError as e:
        r = e.response
    return [r["ResponseMetadata"]["HTTPStatusCode"], r.get("Error", {}).get("Code"), r.get("ETag")]


def check_sequence():
    a, b, c, d = nodes.values()
    key = "ordered"
    def put(node, body, **kw):
        return call(node.put_object, Key=key, Body=body, **kw)
    def verify(data):
        for node in nodes.values():
            assert node.get_object(Bucket=bucket, Key=key)["Body"].read() == data
    first = put(a, b"initial", IfNoneMatch="*")
    assert first[0] == 200 and first[2]
    assert put(b, b"duplicate", IfNoneMatch="*")[0] == 412
    verify(b"initial")
    fresh = put(c, b"fresh", IfMatch=first[2])
    assert fresh[0] == 200 and fresh[2] != first[2]
    assert put(d, b"stale", IfMatch=first[2])[0] == 412
    assert call(b.delete_object, Key=key, IfMatch=first[2])[0] == 412
    verify(b"fresh")
    same = put(d, b"fresh", IfMatch=fresh[2])
    meta = put(b, b"fresh", Metadata={"revision": "2"}, IfMatch=same[2])
    assert same[0] == meta[0] == 200
    for node in nodes.values():
        assert node.head_object(Bucket=bucket, Key=key)["Metadata"]["revision"] == "2"
    verify(b"fresh")
    assert call(a.delete_object, Key=key, IfMatch=meta[2])[0] == 204
    for node in nodes.values():
        assert call(node.get_object, Key=key)[0] == 404
    print("PASS ordered, stale delete after PUT, current delete, four 404s",
          "same_etag", same[2] == fresh[2], "metadata_etag", meta[2] == same[2])


def observe(node, key):
    h = node.head_object(Bucket=bucket, Key=key)
    g = node.get_object(Bucket=bucket, Key=key)
    data = g["Body"].read()
    return [h["ETag"], g["ETag"], h["ContentLength"], len(data), sha256(data).hexdigest()]


def race(pool, pair, mode, ops, iteration):
    key = f"{pair}-{mode}-{ops}-{iteration}"
    order = pair[::-1] if iteration % 2 else pair
    cond = {"IfNoneMatch": "*"}
    if mode == "replace":
        initial = nodes[order[0]].put_object(Bucket=bucket, Key=key, Body=b"old")
        cond = {"IfMatch": initial["ETag"]}
    gate = Barrier(2, timeout=20)
    uploads = {}
    values = [(key + side).encode() for side in order]

    def submit(idx):
        node = nodes[order[idx]]
        if ops[idx] == "P":
            gate.wait()
            return call(node.put_object, Key=key, Body=values[idx], **cond)
        args = dict(Bucket=bucket, Key=key)
        uid = node.create_multipart_upload(**args)["UploadId"]
        uploads[idx] = uid
        part = node.upload_part(**args, UploadId=uid, PartNumber=1, Body=values[idx])
        gate.wait()
        reply = call(node.complete_multipart_upload, Key=key, UploadId=uid,
                     MultipartUpload={"Parts": [{"PartNumber": 1, "ETag": part["ETag"]}]}, **cond)
        if reply[0] == 200:
            del uploads[idx]
        return reply

    start = time.monotonic()
    futures = [pool.submit(submit, i) for i in range(2)]
    try:
        replies = [f.result() for f in futures]
        reads = list(pool.map(lambda node: observe(node, key), nodes.values()))
        codes = [r[0] for r in replies]
        valid = sorted(codes) in ([200, 412], [200, 409])
        expected = None
        if valid:
            win = codes.index(200)
            etag, data = replies[win][2], values[win]
            expected = [etag, etag, len(data), len(data), sha256(data).hexdigest()]
        return dict(run=bucket, key=key, order=order, replies=replies, expected=expected,
                    reads=reads, ok=valid and all(r == expected for r in reads),
                    ms=round(1000 * (time.monotonic() - start), 2))
    finally:
        for f in futures:
            f.exception()
        for idx, uid in uploads.items():
            assert call(nodes[order[idx]].abort_multipart_upload, Key=key, UploadId=uid)[0] in (204, 404)


check_sequence()
failed = 0
with ThreadPoolExecutor(4) as pool:
    for ab, mode, ops, n in product(combinations(nodes, 2), ("create", "replace"), ("PP", "MM", "PM"), range(10)):
        row = race(pool, "".join(ab), mode, ops, n)
        print(json.dumps(row, separators=(",", ":")), flush=True)
        failed += not row["ok"]
if failed:
    raise SystemExit(f"{failed} failed races, stop D1 FUSE tests")
print("PASS 360 races")
