import hashlib
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config

s = boto3.client(
    "s3",
    endpoint_url="http://127.0.0.1:9000",
    region_name="us-east-1",
    aws_access_key_id=os.environ["RUSTFS_ACCESS_KEY"],
    aws_secret_access_key=os.environ["RUSTFS_SECRET_KEY"],
    config=Config(s3={"addressing_style": "path"}, max_pool_connections=24),
)
bucket = os.environ["BUCKET"]


def put(pair):
    k, data = pair
    s.put_object(Bucket=bucket, Key=k, Body=data)
    return k, len(data), hashlib.sha256(data).hexdigest()


rng = random.Random(42)
items = [(f"small/{i:05}", rng.randbytes(4096)) for i in range(10001)]
items += [("edge/a", b"a"), ("edge/a/b", b"b"), ("edge/a-1", b"c")]
if "directory" in sys.argv:
    items.extend([("empty/", b""), ("中文 空格+%2F", b"test")])
with ThreadPoolExecutor(24) as pool:
    for row in pool.map(put, items):
        print(*row)
if "directory" in sys.argv:
    sys.exit(0)
block = random.Random(42).randbytes(2**20)
print(*put(("large", block * 1024)))
