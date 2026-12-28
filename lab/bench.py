"""Read-only T05/T20/P05 runner, inside the isolated reader container."""

import concurrent.futures as cf
import contextlib
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from threading import Barrier
from pathlib import Path

import boto3
from botocore.config import Config

bucket = os.environ["BUCKET"]
env = dict(
    os.environ,
    AWS_ACCESS_KEY_ID=os.environ["READER"],
    AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"],
)
endpoint = "http://127.0.0.1:9080"
s3 = boto3.client(
    "s3",
    endpoint_url=endpoint,
    aws_access_key_id=env["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=env["AWS_SECRET_ACCESS_KEY"],
    region_name="us-east-1",
    config=Config(s3={"addressing_style": "path"}),
)
block = random.Random(42).randbytes(2**20)
double = block * 2
rng = random.Random(42)
offsets = [rng.randrange(2**30 - 65536 + 1) for _ in range(1000)]
clock = time.monotonic
events = open("/counts/events", "rb")
events.seek(0, 2)
names = {f"{i:05}" for i in range(10001)}


@contextlib.contextmanager
def mounted(tool):
    if tool == "direct":
        yield None, os.getpid()
        return
    with tempfile.TemporaryDirectory() as d:
        root = Path(d) / "mnt"
        root.mkdir()
        creds = Path(d) / "passwd"
        creds.touch(mode=0o600)
        creds.write_text(
            os.environ["READER"] + ":" + os.environ["READER_SECRET"] + "\n"
        )
        client_env = env.copy()
        if tool in ("rustfs-fuse", "base", "p03", "p04"):
            if tool == "p03":
                client_env["RUSTFS_FUSE_LAB_COALESCE"] = "1"
            if tool == "p04":
                client_env["RUSTFS_FUSE_LAB_LIST_TTL_MS"] = "3000"
            cmd = [f"/client/{tool}", "mount", bucket, str(root),
                   "--endpoint", endpoint, "--allow-http", "--read-only"]
        elif tool.startswith("s3fs"):
            opt = f"ro,url={endpoint},use_path_request_style,passwd_file={creds}"
            if tool == "s3fs-v2":
                opt += ",listobjectsv2"
            cmd = ["s3fs", bucket, str(root), "-f", "-o", opt]
        else:
            cmd = [
                "rclone",
                "mount",
                ":s3:" + bucket,
                str(root),
                "--s3-provider",
                "Other",
                "--s3-env-auth",
                "--s3-endpoint",
                endpoint,
                "--s3-region",
                "us-east-1",
                "--read-only",
                "--config",
                "/dev/null",
            ]
            if tool == "rclone-zero":
                cmd += ["--dir-cache-time", "0s", "--vfs-cache-mode", "off"]
        proc = subprocess.Popen(cmd, env=client_env, stdout=subprocess.DEVNULL)
        try:
            for _ in range(300):
                if os.path.ismount(root):
                    break
                assert proc.poll() is None
                time.sleep(0.05)
            assert os.path.ismount(root)
            yield root, proc.pid
        finally:
            if os.path.ismount(root):
                subprocess.run(["fusermount3", "-u", root], check=True)
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


def stats():
    counts = dict(LIST=0, GET=0, HEAD=0, body=0, http_errors=0)
    for line in events:
        op, code, size = line.split()
        counts[op.decode()] += 1
        counts["body"] += int(size)
        counts["http_errors"] += int(int(code) >= 400)
    return counts


def meta(root, n, window=5):
    t = clock()
    with os.scandir(root / "small") as it:
        first = next(it).name
        begin = clock() - t
        keys = [first] + [x.name for x in it]
    elapsed = clock() - t
    assert len(keys) == len(names) and set(keys) == names
    listing = stats()

    def check(i):
        done = 0
        for key in keys[i::n]:
            if window is not None and clock() - t >= window:
                break
            assert (root / "small" / key).stat().st_size == 4096
            done += 1
        return done

    t = clock()
    with cf.ThreadPoolExecutor(n) as pool:
        completed = sum(pool.map(check, range(n)))
    return dict(
        stat_completed=completed,
        first_ms=begin * 1000,
        list_s=elapsed,
        listing=listing,
        stat_s=clock() - t,
        stat=stats(),
    )


def measure(root, n, random_io):
    def worker(i):
        samples = []
        with contextlib.ExitStack() as stack:
            if root:
                fd = stack.enter_context(
                    (root / "large").open("rb", buffering=0)
                ).fileno()

            def read(off, size):
                if root:
                    return os.pread(fd, size, off)
                return s3.get_object(
                    Bucket=bucket, Key="large", Range=f"bytes={off}-{off + size - 1}"
                )["Body"].read()

            if random_io:
                for off in offsets[i::n]:
                    t = clock()
                    data = read(off, 65536)
                    samples.append(clock() - t)
                    start = off % len(block)
                    assert data == double[start : start + 65536]
            else:
                for j in range(i * 1024 // n, (i + 1) * 1024 // n):
                    assert read(j * len(block), len(block)) == block
        return samples

    t = clock()
    with cf.ThreadPoolExecutor(n) as pool:
        samples = sorted(x for group in pool.map(worker, range(n)) for x in group)
    elapsed = clock() - t
    time.sleep(0.1)
    result = stats()
    mib = 62.5 if random_io else 1024
    result.update(
        seconds=elapsed, mib_s=mib / elapsed, ratio=result["body"] / mib / 2**20
    )
    if random_io:
        assert len(samples) == 1000
        result["p95_ms"] = samples[949] * 1000
    return result


def same_key(root):
    gate = Barrier(8, timeout=10)
    path = root / "small" / "00000"

    def reader(_):
        for _ in range(32):
            gate.wait()
            assert path.stat().st_size == 4096

    with cf.ThreadPoolExecutor(8) as pool:
        list(pool.map(reader, range(8)))
    time.sleep(.1)
    return stats()


def run():
    tools = ["s3fs", "rclone", "direct", "s3fs-v2", "rclone-zero"]
    if sys.argv[1] == "compare":
        tools.insert(0, "rustfs-fuse")
    reads_only = sys.argv[1] == "p05-read"
    patch = sys.argv[1] == "p05" or reads_only
    if patch:
        tools = ["base", "p03", "p04"]
    for rep in range(5):
        for n in [1, 8] if rep % 2 == 0 else [8, 1]:
            shift = rep % len(tools)
            for tool in tools[shift:] + tools[:shift]:
                with mounted(tool) as (root, pid):
                    for cycle in ("first", "repeat"):
                        result = dict(rep=rep, n=n, tool=tool, cycle=cycle)
                        stats()
                        if root and not reads_only:
                            result.update(meta(root, n))
                        result["seq"] = measure(root, n, False)
                        result["rand"] = measure(root, n, True)
                        result["rss_kib"] = int(
                            next(
                                x
                                for x in Path(f"/proc/{pid}/status")
                                .read_text()
                                .splitlines()
                                if x.startswith("VmHWM:")
                            ).split()[1]
                        )
                        print(json.dumps(result), flush=True)
                    if patch and not reads_only:
                        stats()
                        full = meta(root, n, window=None)
                        assert full["stat_completed"] == len(names)
                        if n == 8:
                            full["same_key"] = same_key(root)
                        print(json.dumps(dict(full, rep=rep, n=n, tool=tool,
                                              cycle="full")), flush=True)
                    if root and rep == 0 and n == 1:
                        path = root / "edge" / "a"
                        if tool == "rustfs-fuse" or patch:
                            assert path.is_dir() and (path / "b").is_file()
                        print(
                            tool,
                            "edge",
                            os.listdir(root / "edge"),
                            "directory",
                            path.is_dir(),
                            "child",
                            (path / "b").is_file(),
                            file=sys.stderr,
                            flush=True,
                        )


if __name__ == "__main__" and sys.argv[1] in ("run", "compare", "p05", "p05-read"):
    run()
