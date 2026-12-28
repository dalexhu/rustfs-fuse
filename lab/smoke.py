"""Small compatibility run only. Do not rank clients using these timings."""

import os
import random
import subprocess
import tempfile
import time
from pathlib import Path

import boto3
from botocore.config import Config

bucket = os.environ["BUCKET"]
user, secret = os.environ["READER"], os.environ["READER_SECRET"]
endpoint = "http://127.0.0.1:9000"
s3 = boto3.client(
    "s3",
    endpoint_url=endpoint,
    region_name="us-east-1",
    aws_access_key_id=user,
    aws_secret_access_key=secret,
    config=Config(s3={"addressing_style": "path"}),
)
data = random.Random(42).randbytes(16 * 1024**2)
rng = random.Random(42)
offsets = [rng.randrange(len(data) - 65536) for _ in range(32)]


def check(name, read):
    t = time.monotonic()
    assert read(0, len(data)) == data
    mid = time.monotonic()
    for off in offsets:
        assert read(off, 65536) == data[off : off + 65536]
    print(
        name,
        "sequential_ms",
        round((mid - t) * 1000, 2),
        "random_total_ms",
        round((time.monotonic() - mid) * 1000, 2),
        flush=True,
    )


def direct(start, size):
    return s3.get_object(
        Bucket=bucket, Key="bench/data", Range=f"bytes={start}-{start + size - 1}"
    )["Body"].read()


check("direct", direct)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp) / "mnt"
    root.mkdir()
    creds = Path(tmp) / "passwd"
    creds.touch(mode=0o600)
    creds.write_text(f"{user}:{secret}\n")
    env = dict(os.environ, AWS_ACCESS_KEY_ID=user, AWS_SECRET_ACCESS_KEY=secret)
    for cmd in [
        [
            "s3fs",
            bucket,
            str(root),
            "-f",
            "-o",
            f"ro,url={endpoint},use_path_request_style,passwd_file={creds}",
        ],
        [
            "rclone",
            "mount",
            f":s3:{bucket}",
            str(root),
            "--s3-provider",
            "Other",
            "--s3-env-auth",
            "--s3-endpoint",
            endpoint,
            "--s3-region",
            "us-east-1",
            "--read-only",
            "--dir-cache-time",
            "0s",
            "--vfs-cache-mode",
            "off",
            "--config",
            "/dev/null",
        ],
    ]:
        proc = subprocess.Popen(cmd, env=env)
        try:
            for _ in range(200):
                if os.path.ismount(root):
                    break
                assert proc.poll() is None, cmd[0]
                time.sleep(0.05)
            assert os.path.ismount(root)
            folder = root / "bench"
            assert set(os.listdir(folder)) == {"data"} | {str(i) for i in range(32)}
            assert all((folder / str(i)).stat().st_size == 4096 for i in range(32))
            with (folder / "data").open("rb", buffering=0) as f:
                check(cmd[0], lambda off, size: os.pread(f.fileno(), size, off))
        finally:
            if os.path.ismount(root):
                subprocess.run(["fusermount3", "-u", root], check=True)
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)
