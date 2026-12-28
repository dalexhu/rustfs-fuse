"""Linux kernel + actual Rust binary, exclusively in a throwaway RustFS lab."""
import errno
import os
import random
from contextlib import contextmanager
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time

from lab_routes import endpoint
from write_contract import bucket, put, read

assert os.getuid() != 0
env = dict(os.environ, AWS_ACCESS_KEY_ID=os.environ["READER"],
           AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"], AWS_EC2_METADATA_DISABLED="true", RUSTFS_FUSE_LAB_TRACE="1")


def fails(code, fn):
    try:
        fn()
    except OSError as e:
        assert e.errno == code, (code, e)
    else:
        raise AssertionError(f"missing errno {code}")


@contextmanager
def session(mount, stage, dirty=False, quota=3, observer=None):
    url = endpoint("MOUNT") if observer is None else f"http://127.0.0.1:{observer}"
    trace = stage.parent / "trace"
    with trace.open("w") as output:
        proc = subprocess.Popen(["/client", "mount", bucket, mount, "--endpoint",
                             url, "--allow-http", "--experimental-read-write",
                             "--staging-dir", stage, "--staging-mib", str(quota)], env=env, stderr=output)
    try:
        for _ in range(200):
            if os.path.ismount(mount):
                break
            assert proc.poll() is None
            time.sleep(.05)
        assert os.path.ismount(mount)
        assert stage.stat().st_mode & 0o777 == 0o700
        yield trace
    finally:
        if os.path.ismount(mount):
            subprocess.run(["fusermount3", "-u", mount], check=True)
        exit_code = proc.wait(timeout=15)
        if bool(exit_code) != dirty:
            raise AssertionError(trace.read_text()[-600:])
        if dirty:
            assert "staged files remain" in trace.read_text()
        assert stage.exists() == dirty


def exercise(mount, stage, trace):
    doc = mount / "dir/doc"
    for i, mode in enumerate(["yes", "no"]):
        subprocess.run(["vim", "-Nu", "NONE", "-i", "NONE", "-n", "-es",
                        "-c", "set backupdir=. backupskip= writebackup nobackup backupcopy=" + mode + " fsync",
                        "-c", f"%s/edit{i}/edit{i+1}/", "-c", "wq", "doc"],
                       cwd=doc.parent, check=True, timeout=15)
        assert read("dir/doc") == doc.read_bytes() == f"edit{i+1}\n".encode()
        assert read("dir/doc~") is None
        print("PASS Vim backupcopy", mode)
    with doc.open("rb", buffering=0) as old:
        subprocess.run(["sed", "-i", "s/edit2/edit3/", "doc"], cwd=doc.parent, check=True, timeout=10)
        assert old.read() == b"edit2\n"
    assert doc.read_bytes() == read("dir/doc") == b"edit3\n"
    assert os.listdir(doc.parent) == ["doc"]
    print("PASS sed -i and old descriptor")
    with doc.open("r+b", buffering=0) as f:
        fd = f.fileno()
        fails(errno.EBUSY, lambda: os.open(doc, os.O_WRONLY | os.O_TRUNC))
        assert os.pread(fd, 6, 0) == b"edit3\n"
        assert os.pwrite(fd, b"X", 2) == 1
        f.truncate(5)
        assert os.pwrite(fd, b"Z", 8) == 1
        assert doc.read_bytes() == b"edXt3\0\0\0Z" and read("dir/doc") == b"edit3\n"
        assert doc.stat().st_size == 9
        assert all(x.stat().st_mode & 0o777 == 0o600 for x in stage.glob("*.data"))
        before = trace.read_text().count("lab PUT")
        os.fsync(fd)
        assert read("dir/doc") == b"edXt3\0\0\0Z"
        os.fsync(fd)
        assert read("dir/doc") == b"edXt3\0\0\0Z"
        os.close(os.dup(fd))
        assert trace.read_text().count("lab PUT") == before + 1
        assert os.pwrite(fd, b"Y", 2) == 1
        os.fsync(fd)
        assert trace.read_text().count("lab PUT") == before + 2
        assert read("dir/doc") == b"edYt3\0\0\0Z"
        fails(errno.EFBIG, lambda: os.pwrite(fd, b"x", 64 << 20))
        fails(errno.ENOSPC, lambda: f.truncate(4 << 20))
        assert doc.stat().st_size == 9
    print("PASS writer exclusion, local visibility, hole, sync, dup, limits")
    os.truncate(doc, 4)
    assert read("dir/doc") == b"edYt"
    doc.write_bytes(b"short")
    assert read("dir/doc") == b"short"
    (mount / "empty").touch()
    assert read("empty") == b""
    (mount / "empty").unlink()
    assert read("empty") is None
    cp = mount / "copy"
    subprocess.run(["cp", doc, cp], check=True)
    assert read("copy") == b"short"
    with (mount / "big").open("r+b", buffering=0) as f:
        assert os.pwrite(f.fileno(), b"XY", (1 << 20)-1) == 2
    assert read("big") == b"a"*((1 << 20)-1)+b"XYa"
    print("PASS truncate, create, empty, unlink, cp, range boundary")
    rng = random.Random(42)
    expected = bytearray(65536)
    with (mount / "random").open("x+b", buffering=0) as f:
        f.truncate(len(expected))
        for i in range(128):
            pos = rng.randrange(len(expected) - 256)
            chunk = rng.randbytes(rng.randrange(1, 257))
            assert os.pwrite(f.fileno(), chunk, pos) == len(chunk)
            expected[pos:pos+len(chunk)] = chunk
            if i % 32 == 31:
                assert os.pread(f.fileno(), len(expected), 0) == expected
                os.fsync(f.fileno())
                assert read("random") == expected
    print("PASS 128 random writes and four byte-for-byte checkpoint reads")
    return expected


def matrix(root):
    mount = Path(root) / "mount"
    mount.mkdir()
    stage = Path(root) / "stage"
    assert put("dir/doc", b"edit0\n") == 200
    assert put("big", b"a"*((1 << 20)+2)) == 200
    assert put("quota", b"original") == 200
    assert put("protected", b"private", Metadata={"test": "preserve"}) == 200
    with session(mount, stage) as trace:
        fails(errno.EOPNOTSUPP, lambda: (mount / "protected").write_bytes(b"changed"))
        assert read("protected") == b"private"
        expected = exercise(mount, stage, trace)
    with session(mount, stage, dirty=True):
        doc = mount / "dir/doc"
        assert doc.read_bytes() == (mount / "copy").read_bytes() == b"short"
        assert (mount / "random").read_bytes() == expected
        print("PASS remount")
        fd = os.open(mount / "quota", os.O_TRUNC | os.O_WRONLY)
        assert os.write(fd, b"partial") == 7
        fails(errno.ENOSPC, lambda: os.pwrite(fd, b"x", 4 << 20))
        fails(errno.ENOSPC, lambda: os.close(fd))
        assert read("quota") == b"original"
        print("PASS partial edit never committed after quota failure")
        tmp = doc.with_name("tmp")
        tmp.write_bytes(b"replacement")
        fd = os.open(doc, os.O_RDWR)
        assert os.pwrite(fd, b"Q", 0) == 1
        assert put("dir/doc", b"external") == 200
        fails(errno.ESTALE, lambda: os.fsync(fd))
        fails(errno.ESTALE, lambda: os.close(fd))
        assert read("dir/doc") == b"external"
        assert put("dir/tmp", b"external tmp") == 200
        fails(errno.ESTALE, tmp.unlink)
        assert read("dir/tmp") == b"external tmp"
        new = mount / "other"
        new.write_bytes(b"safe")
        assert put("copy", b"external copy") == 200
        fails(errno.ESTALE, lambda: new.replace(mount / "copy"))
        assert read("copy") == b"external copy" and read("other") == b"safe"
        assert put("race", b"winner") == 200
        fails(errno.ESTALE, lambda: (mount / "race").write_bytes(b"loser"))
        assert read("race") == b"winner"
        print("PASS stale overwrite, delete, rename and conditional create")
    assert {p.with_suffix(".key").read_text():p.read_bytes() for p in stage.glob("*.data")} == {
        "dir/doc": b"Qhort", "race": b"loser", "quota": b"partial"}
    print("PASS retained staged conflicts, nonzero shutdown")

    if os.getenv("RFF_VERIFY_ALL"):
        export = Path(root) / "export"
        subprocess.run(["/client", "recover", "--staging-dir", stage, "--export-dir", export],
                       check=True, stdout=subprocess.DEVNULL, timeout=20)
        assert sorted(p.read_bytes() for p in export.glob("*.data")) == [b"Qhort", b"loser", b"partial"]
        print("PASS exported conflict and quota drafts")


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        matrix(root)
