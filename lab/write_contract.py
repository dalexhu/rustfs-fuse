"""Check conditional S3 operations only in the lab's isolated, disposable RustFS."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from threading import Barrier

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from lab_routes import endpoint

bucket = os.environ["BUCKET"]
assert bucket.startswith("rff-")


def connect(role, route=None):
    return boto3.client(
        "s3", endpoint_url=endpoint(role, route), region_name="us-east-1",
        aws_access_key_id=os.environ["READER"], aws_secret_access_key=os.environ["READER_SECRET"],
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 0}),
    )


client = connect("WRITER")
reader = connect("READ") if endpoint("READ") != endpoint("WRITER") else client


def status(op, **args):
    try:
        response = op(Bucket=bucket, **args)
    except ClientError as err:
        response = err.response
    return response["ResponseMetadata"]["HTTPStatusCode"]


def put(key, data, **kw):
    return status(client.put_object, Key=key, Body=data, **kw)


def read_one(node, key):
    try:
        r = node.get_object(Bucket=bucket, Key=key)
    except ClientError as err:
        if err.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return None
        raise
    return r["Body"].read()


def direct_clients():
    if os.getenv("RFF_LAYOUT") != "D1":
        return [reader]
    return [connect("READ", node) for node in "ABCD"]


observers = direct_clients() if os.getenv("RFF_VERIFY_ALL") == "1" else [reader]


def read(key):
    data = read_one(observers[0], key)
    for node in observers[1:]:
        assert read_one(node, key) == data, f"first GET mismatch for {key}"
    return data


def version(key):
    return reader.head_object(Bucket=bucket, Key=key)["ETag"]


def multipart(key, data, *, barrier=None, **condition):
    args = dict(Bucket=bucket, Key=key)
    upload = client.create_multipart_upload(**args)["UploadId"]
    try:
        part = client.upload_part(**args, UploadId=upload, PartNumber=1, Body=data)
        if barrier is not None:
            barrier.wait()
        result = status(client.complete_multipart_upload, Key=key, UploadId=upload,
                        MultipartUpload={"Parts": [{"PartNumber": 1, "ETag": part["ETag"]}]},
                        **condition)
        if result == 200:
            upload = None
        return result
    finally:
        if upload:
            assert status(client.abort_multipart_upload, Key=key, UploadId=upload) in (204, 404)


def check(op, name):
    key = name
    first = op(key, b"first", IfNoneMatch="*")
    assert first == 200 and read(key) == b"first"
    stale = version(key)
    duplicate = op(key, b"lost", IfNoneMatch="*")
    protected = read(key) == b"first"
    replace = op(key, b"second", IfMatch=version(key))
    assert replace == 200 and read(key) == b"second"
    conflict = op(key, b"lost", IfMatch=stale)
    intact = read(key) == b"second"
    print(json.dumps(dict(op=name, create=first, duplicate=duplicate, protected=protected,
                          replace=replace, stale=conflict, intact=intact)))
    return duplicate == conflict == 412 and protected and intact


def race(create, pair):
    wins = 0
    for i in range(10):
        key = f"race-{pair}-{create}-{i}"
        condition = {"IfNoneMatch": "*"}
        if not create:
            assert put(key, b"initial") == 200
            condition = {"IfMatch": version(key)}
        barrier = Barrier(2, timeout=10)

        def write(kind, data):
            if kind == "M":
                return multipart(key, data, barrier=barrier, **condition)
            barrier.wait()
            return put(key, data, **condition)

        values = [b"one", b"two"]
        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(write, pair, values))
        if sorted(codes) in ([200, 412], [200, 409]) and read(key) == values[codes.index(200)]:
            wins += 1
    print(json.dumps(dict(op="create race" if create else "replace race", pair=pair, single_winner=wins, trials=10)))
    return wins == 10


def deletion():
    key = "remove"
    assert put(key, b"old") == 200
    stale = version(key)
    assert put(key, b"fresh") == 200
    conflict = status(client.delete_object, Key=key, IfMatch=stale)
    intact = read(key) == b"fresh"
    if not intact:
        assert put(key, b"fresh") == 200
    current = status(client.delete_object, Key=key, IfMatch=version(key))
    gone = read(key) is None
    print(json.dumps(dict(op="delete", stale=conflict, intact=intact, current=current, gone=gone)))
    return conflict == 412 and intact and current == 204 and gone


if __name__ == "__main__":
    results = [check(put, "put"), check(multipart, "multipart"), deletion()]
    for pair in ("PP", "MM", "PM"):
        results.extend([race(True, pair), race(False, pair)])
    if not all(results):
        raise SystemExit("Conditional operation mismatch. Do not enable general read-write mounts.")
    from editor_probe import probe
    probe(client, bucket, put, read, version)
