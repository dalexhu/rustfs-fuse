import hashlib
import os
import random
import sys
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def client(key, secret):
    return boto3.client(
        "s3",
        endpoint_url="http://127.0.0.1:9000",
        region_name="us-east-1",
        aws_access_key_id=os.environ[key],
        aws_secret_access_key=os.environ[secret],
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 0}),
    )


bucket = os.environ["BUCKET"]
writer = client("RUSTFS_ACCESS_KEY", "RUSTFS_SECRET_KEY")
reader = client("READER", "READER_SECRET")


if "changes" in sys.argv:
    for key in ("same", "short", "deleted", "grow"):
        writer.put_object(Bucket=bucket, Key=key, Body=b"a"*4096)
    writer.put_object(Bucket=bucket, Key="zero", Body=b"")
    sys.exit(0)

if "mutate" in sys.argv:
    for key, size in [("same",4096),("short",31),("grow",8192)]:
        writer.put_object(Bucket=bucket, Key=key, Body=b"b"*size)
    writer.delete_object(Bucket=bucket, Key="deleted")
    sys.exit(0)

if "replace" in sys.argv:
    for key, size in [("plain",65539), ("multi",5243213)]:
        writer.put_object(Bucket=bucket, Key=key, Body=b"z"*size)
    sys.exit(0)

assert reader.list_objects_v2(Bucket=bucket)["KeyCount"] == 0
try:
    reader.put_object(Bucket=bucket, Key="forbidden", Body=b"x")
except ClientError as exc:
    assert exc.response["ResponseMetadata"]["HTTPStatusCode"] == 403
    print("readonly PUT 403")
else:
    raise RuntimeError("reader can write")

rng = random.Random(42)
keys = ["a", "a-1", "a/b", "中文 空格+%2F", "empty/", "plain", "multi"]
for key in keys[:-1]:
    writer.put_object(Bucket=bucket, Key=key, Body=b"" if key.endswith("/") else b"x")
for key, length in [("plain", 65539), ("multi", 5 * 1024**2 + 333)]:
    args = {"Bucket": bucket, "Key": key}
    data = rng.randbytes(length)
    if key == "plain":
        writer.put_object(**args, Body=data)
    else:
        upload = writer.create_multipart_upload(**args)["UploadId"]
        parts = []
        for i, piece in enumerate((data[:-333], data[-333:]), 1):
            resp = writer.upload_part(**args, UploadId=upload, PartNumber=i, Body=piece)
            parts.append({"PartNumber": i, "ETag": resp["ETag"]})
        writer.complete_multipart_upload(
            **args, UploadId=upload, MultipartUpload={"Parts": parts}
        )
    tag = reader.head_object(**args)["ETag"]
    assert tag.startswith('"') and tag.endswith('"')
    assert reader.get_object(**args)["Body"].read() == data
    print(key, length, hashlib.sha256(data).hexdigest())
    for start in (0, length - 31):
        end = start + 30
        obj = reader.get_object(**args, Range=f"bytes={start}-{end}", IfMatch=tag)
        code = obj["ResponseMetadata"]["HTTPStatusCode"]
        print(
            key,
            code,
            obj["ContentRange"],
            obj["ContentLength"],
            "etag-match",
            obj["ETag"] == tag,
        )
        assert code == 206 and obj["ETag"] == tag
        assert obj["ContentRange"] == f"bytes {start}-{end}/{length}"
        assert (
            obj["ContentLength"] == 31 and obj["Body"].read() == data[start : end + 1]
        )
    if "sdk" in sys.argv:
        Path(f"/fixtures/{key}.etag").write_text(tag)
        for start in (0,length-31):
            Path(f"/fixtures/{key}.{start}").write_bytes(data[start:start+31])
        continue
    writer.put_object(**args, Body=b"z" * length)
    try:
        reader.get_object(**args, Range="bytes=0-30", IfMatch=tag)
    except ClientError as exc:
        code = exc.response["ResponseMetadata"]["HTTPStatusCode"]
        print(key, "stale", code)
        assert code == 412
    else:
        raise RuntimeError("stale range accepted")


def listing(**kwargs):
    pages = reader.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, PaginationConfig={"PageSize": 1}, **kwargs
    )
    names = []
    for page in pages:
        names.extend(x["Key"] for x in page.get("Contents", []))
        names.extend(x["Prefix"] for x in page.get("CommonPrefixes", []))
    return sorted(names)


assert listing() == sorted(keys)
assert listing(Delimiter="/") == sorted(["a/" if k == "a/b" else k for k in keys])
assert listing(Prefix="a/") == ["a/b"]
assert reader.get_object(Bucket=bucket, Key=keys[3])["Body"].read() == b"x"
print("pagination, encoding, implicit directory OK")

if "sdk" in sys.argv:
    sys.exit(0)

for i in range(32):
    writer.put_object(Bucket=bucket, Key=f"bench/{i}", Body=bytes([i]) * 4096)
writer.put_object(
    Bucket=bucket, Key="bench/data", Body=random.Random(42).randbytes(16 * 1024**2)
)
