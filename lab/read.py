"""T16–T18. Only the Rust mount uses the audited loopback proxy."""
import concurrent.futures
import contextlib
import errno
import hashlib
import os
import random
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

import boto3
from botocore.config import Config

bucket = os.environ["BUCKET"]
env = dict(os.environ, AWS_ACCESS_KEY_ID=os.environ["READER"],
           AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"])
client = boto3.client("s3", endpoint_url="http://127.0.0.1:9000",
                      aws_access_key_id=env["AWS_ACCESS_KEY_ID"],
                      aws_secret_access_key=env["AWS_SECRET_ACCESS_KEY"],
                      config=Config(s3={"addressing_style": "path"}), region_name="us-east-1")


def inventory():
    listing = client.list_objects_v2(Bucket=bucket)
    assert not listing["IsTruncated"]
    return sorted((item["Key"], item["Size"], item["ETag"], item["LastModified"])
                  for item in listing["Contents"])


def audit():
    lines = Path("/fixtures/events").read_text().splitlines()
    counts = Counter()
    for row in lines:
        op, status, conditional, ranged = row.split()
        assert op in ("HEAD", "GET", "LIST"), row
        if op == "GET":
            assert conditional == ranged == "1", row
            counts[int(status)] += 1
    return counts


def verify_reads(root, tmp):
    rng = random.Random(42)
    for key, size in [("plain", 65539), ("multi", 5243213), ("zero", 0)]:
        data = rng.randbytes(size)
        path = root / key
        before = audit()
        with path.open("rb", buffering=0) as f:
            assert os.pread(f.fileno(), 0, 0) == b""
            assert os.pread(f.fileno(), 8, size) == b""
        assert audit() == before
        assert subprocess.check_output(["cat", path]) == data
        subprocess.run(["cp", path, tmp / key], check=True)
        assert (tmp / key).read_bytes() == data
        digest = subprocess.check_output(["sha256sum", path], text=True).split()[0]
        assert digest == hashlib.sha256(data).hexdigest()
        print(key, size, digest)
        if not size:
            assert audit() == before
            continue
        offsets = [random.Random(i).randrange(size) for i in range(128)]
        with path.open("rb", buffering=0) as f:
            def check(off):
                assert os.pread(f.fileno(), 65536, off) == data[off:off+65536]
            with concurrent.futures.ThreadPoolExecutor(8) as pool:
                list(pool.map(check, offsets))
    print("cat, cp, sha256sum, 256 concurrent preads, zero/EOF OK")


def verify_readonly(root):
    before = inventory()
    f = root / "plain"
    new = root / "new"
    for command in [["touch", new], ["touch", f], ["sh", "-c", 'echo test > "$1"', "sh", f],
                    ["truncate", "-s", "0", f], ["mkdir", new], ["rm", f], ["mv", f, new],
                    ["chmod", "600", f], ["ln", f, new], ["ln", "-s", "plain", new]]:
        result = subprocess.run(command, stderr=subprocess.DEVNULL)
        assert result.returncode != 0, command[0]
    try:
        os.setxattr(f, "user.fixture", b"blocked")
    except OSError as exc:
        assert exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM, errno.ENOTSUP)
    else:
        raise AssertionError("xattr write succeeded")
    assert before == inventory()
    audit()
    print("11 write attempts rejected, inventory unchanged")


def verify_changes(root):
    with contextlib.ExitStack() as stack:
        files = {key: stack.enter_context((root/key).open("rb", buffering=0))
                 for key in ("same", "short", "deleted", "grow")}
        for f in files.values():
            assert f.read(32) == b"a"*32
        Path("/tmp/opened").touch()
        for _ in range(300):
            if Path("/tmp/mutated").exists():
                break
            time.sleep(.1)
        else:
            raise TimeoutError("writer did not finish")
        before = audit()
        assert os.pread(files["grow"].fileno(), 16, 4096) == b""
        assert audit() == before
        for key, f in files.items():
            for _ in range(2):
                try:
                    os.pread(f.fileno(), 16, 512)
                except OSError as exc:
                    assert exc.errno == errno.ESTALE, (key, exc.errno)
                else:
                    raise AssertionError(key)
        assert sum((audit()-before).values()) == 4
        for key, size in [("same",4096),("short",31),("grow",8192)]:
            assert (root/key).read_bytes() == b"b"*size
        try:
            (root/"deleted").open("rb")
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("deleted file reopened")
        print("same size, shrink, delete, grow: sticky ESTALE and reopen OK")


assert os.getuid() != 0
with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    root = tmp / "mount"
    root.mkdir()
    proc = subprocess.Popen(["/fixtures/rustfs-fuse", "mount", bucket, root, "--read-only",
                             "--endpoint", "http://127.0.0.1:9080", "--allow-http"], env=env)
    try:
        for _ in range(300):
            if os.path.ismount(root):
                break
            assert proc.poll() is None
            time.sleep(.05)
        assert os.path.ismount(root)
        verify_reads(root, tmp)
        verify_readonly(root)
        verify_changes(root)
        subprocess.run(["fusermount3", "-u", root], check=True)
        assert proc.wait(timeout=10) == 0 and not os.path.ismount(root)
        counts = audit()
        assert counts[206] >= 256
        print("conditional range GETs", counts)
    finally:
        if os.path.ismount(root):
            subprocess.run(["fusermount3", "-u", root], check=True)
        if proc.poll() is None:
            proc.kill()
            proc.wait()
