"""Boundary, replacement, conflict and rollback checks for the packaged client."""
from hashlib import sha256
import errno
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from lab_routes import endpoint
from rust_editor import session, env, fails
from write_contract import bucket, client, put, read

original = b"baseline\n"
limit = 64 << 20
stable = "/tmp/rustfs-fuse-v0.1.0-linux-x86_64/rustfs-fuse"


def boundary(root, mount):
    stage = root / "staging"
    assert put("baseline", original) == 200
    assert put("removed", b"remote") == 200
    with session(mount, stage, quota=128):
        target = mount / "limit"
        with target.open("x+b", buffering=0) as f:
            assert os.pwrite(f.fileno(), b"!", limit - 1) == 1
            os.fsync(f.fileno())
            expected = bytes(limit-1) + b"!"
            assert read("limit") == expected
            fails(errno.EFBIG, lambda: os.pwrite(f.fileno(), b"x", limit))
        assert read("limit") == expected
        print("PASS 64 MiB, overflow unchanged", sha256(expected).hexdigest())
        src, dst = mount / "draft", mount / "final"
        dst.write_bytes(b"previous")
        src.write_bytes(b"saved")
        assert read("draft") == b"saved" and read("final") == b"previous"
        src.replace(dst)
        assert read("draft") is None and read("final") == b"saved"
        print("PASS replacement source and target")
    with session(mount, stage, dirty=True):
        fd = os.open(mount / "removed", os.O_RDWR)
        assert os.pwrite(fd, b"X", 0) == 1
        client.delete_object(Bucket=bucket, Key="removed")
        fails(errno.ESTALE, lambda: os.fsync(fd))
        fails(errno.ESTALE, lambda: os.close(fd))
        assert read("removed") is None
    out = root / "out"
    subprocess.run(["/client", "recover", "--staging-dir", stage, "--export-dir", out],
                   check=True, stdout=subprocess.DEVNULL, timeout=20)
    assert [p.read_bytes() for p in out.glob("*.data")] == [b"Xemote"]
    print("PASS external delete, ESTALE, draft export")
    if os.environ.get("RFF_LAYOUT") == "D1":
        os.environ["RFF_MOUNT"] = "D"
    with session(mount, stage.parent / "again", quota=128):
        assert (mount / "limit").read_bytes() == expected
        assert (mount / "final").read_bytes() == b"saved"
        assert (mount / "random").read_bytes() == read("random")
    print("PASS independent remount", endpoint("MOUNT"))


def rollback(mount):
    assert put("denied", b"forbidden") == 403
    proc = subprocess.Popen([stable, "mount", bucket, mount, "--endpoint", endpoint("MOUNT"),
                             "--allow-http", "--read-only"], env=env)
    try:
        for _ in range(200):
            if os.path.ismount(mount):
                break
            assert proc.poll() is None
            time.sleep(.05)
        assert os.path.ismount(mount)
        assert (mount / "baseline").read_bytes() == original
        assert (mount / "final").read_bytes() == b"saved"
        assert (mount / "random").read_bytes() == read("random")
        fails(errno.EROFS, lambda: (mount / "blocked").touch())
    finally:
        if os.path.ismount(mount):
            subprocess.run(["fusermount3", "-u", mount], check=True)
        assert proc.wait(timeout=15) == 0
    print("PASS write revoked (403), v0.1.0 read-only rollback")


with TemporaryDirectory() as tmp:
    root = Path(tmp)
    mount = root / "mnt"
    mount.mkdir()
    if sys.argv[1] == "boundary":
        boundary(root, mount)
    elif sys.argv[1] == "rollback":
        rollback(mount)
    else:
        raise ValueError("unknown case")
