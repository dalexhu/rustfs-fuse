"""Single-document experiment. Only run in a throwaway lab container.

Only doc is backed by S3. All other names are disposable local scratch files.
No concurrent local application writers, recovery or general rename support.
"""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from fusepy import FUSE, FuseOSError, Operations
from write_contract import bucket, client, put, read, version

KEY = "editor-mount"


class Document(Operations):
    def __init__(self, stage):
        self.root = stage
        self.doc = stage / "doc"
        self.tag = version(KEY)
        self.doc.write_bytes(client.get_object(Bucket=bucket, Key=KEY, IfMatch=self.tag)["Body"].read())
        self.dirty = False

    def local(self, path):
        if path == "/":
            return self.root
        name = path[1:]
        if not name or "/" in name or name in (".", ".."):
            raise FuseOSError(errno.ENOENT)
        return self.root / name

    def getattr(self, path, fh=None):
        st = self.local(path).stat()
        return {k: getattr(st, k) for k in (
            "st_size", "st_uid", "st_gid", "st_mode", "st_nlink", "st_mtime", "st_ctime", "st_atime")}

    def readdir(self, path, fh):
        return [".", "..", *os.listdir(self.root)]

    def open(self, path, flags):
        return os.open(self.local(path), flags | os.O_NOFOLLOW)

    def create(self, path, mode, fi=None):
        fd = self.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL)
        os.fchmod(fd, mode)
        if path == "/doc":
            self.dirty = True
        return fd

    def read(self, path, size, offset, fh):
        return os.pread(fh, size, offset)

    def write(self, path, data, offset, fh):
        count = os.pwrite(fh, data, offset)
        if path == "/doc":
            self.dirty = True
        return count

    def truncate(self, path, length, fh=None):
        os.truncate(self.local(path), length)
        if path == "/doc":
            self.dirty = True
        return 0

    def publish(self, path):
        try:
            result = client.put_object(Bucket=bucket, Key=KEY, Body=path.read_bytes(), IfMatch=self.tag)
        except client.exceptions.ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] in (409, 412):
                raise FuseOSError(errno.ESTALE) from exc
            raise FuseOSError(errno.EIO) from exc
        self.tag = result["ETag"]
        self.dirty = False

    def flush(self, path, fh):
        if path == "/doc" and self.dirty:
            self.publish(self.doc)
        return 0

    def fsync(self, path, datasync, fh):
        os.fsync(fh)
        return self.flush(path, fh)

    def release(self, path, fh):
        os.close(fh)
        return 0

    def rename(self, old, new):
        source, target = self.local(old), self.local(new)
        if target == self.doc:
            self.publish(source)
        os.replace(source, target)
        return 0

    def unlink(self, path):
        if path == "/doc":
            raise FuseOSError(errno.EPERM)
        self.local(path).unlink()
        return 0

    def chmod(self, path, mode):
        os.chmod(self.local(path), mode)
        return 0

    def chown(self, path, uid, gid):
        os.chown(self.local(path), uid, gid)
        return 0


def expect_stale(action):
    try:
        action()
    except OSError as exc:
        assert exc.errno == errno.ESTALE, exc
    else:
        raise AssertionError("unexpected overwrite")


def exercise(mount, stage):
    doc = mount / "doc"
    for i, mode in enumerate(["yes", "no"]):
        subprocess.run(["vim", "-Nu", "NONE", "-i", "NONE", "-n", "-es",
                        "-c", "set backupdir=. backupskip= writebackup nobackup backupcopy=" + mode + " fsync",
                        "-c", f"%s/edit{i}/edit{i+1}/", "-c", "wq", "doc"], cwd=mount, check=True, timeout=10)
        assert read(KEY) == doc.read_bytes() == f"edit{i+1}\n".encode()
        print(json.dumps(dict(vim_backupcopy=mode, verified=True)))
    subprocess.run(["sed", "-i", "s/edit2/edit3/", "doc"], cwd=mount, check=True, timeout=10)
    assert read(KEY) == doc.read_bytes() == b"edit3\n"
    print(json.dumps(dict(sed_replace=True)))
    with doc.open("r+b", buffering=0) as f:
        assert os.pwrite(f.fileno(), b"X", 2) == 1
        f.truncate(5)
        assert os.pwrite(f.fileno(), b"Z", 8) == 1
        os.fsync(f.fileno())
        assert read(KEY) == f.read() == b"edXt3\0\0\0Z"
        os.fsync(f.fileno())
        assert os.pwrite(f.fileno(), b"Y", 2) == 1
        os.fsync(f.fileno())
        assert read(KEY) == b"edYt3\0\0\0Z"
    print(json.dumps(dict(random_fsync=True, rewrite_after_sync=True)))
    tmp = mount / "scratch"
    tmp.write_bytes(b"local")
    assert put(KEY, b"external") == 200
    expect_stale(lambda: tmp.replace(doc))
    assert read(KEY) == b"external" and (stage / "scratch").read_bytes() == b"local"
    print(json.dumps(dict(conflict="ESTALE", remote_verified=True, scratch_verified=True)))
    fd = os.open(doc, os.O_RDWR)
    assert os.pwrite(fd, b"Q", 0) == 1
    expect_stale(lambda: os.fsync(fd))
    expect_stale(lambda: os.close(fd))
    assert read(KEY) == b"external" and (stage / "doc").read_bytes() == b"QdYt3\0\0\0Z"
    print(json.dumps(dict(stale_fsync=True, stale_close=True, local_verified=True)))


def main():
    assert os.getuid() != 0
    if len(sys.argv) == 3:
        FUSE(Document(Path(sys.argv[1])), sys.argv[2], foreground=True, nothreads=True,
             direct_io=True, attr_timeout=0, entry_timeout=0, negative_timeout=0)
        return
    assert put(KEY, b"edit0\n", IfNoneMatch="*") == 200
    with TemporaryDirectory() as parent:
        stage, mount = Path(parent) / "stage", Path(parent) / "mount"
        stage.mkdir()
        mount.mkdir()
        proc = subprocess.Popen([sys.executable, __file__, stage, mount])
        try:
            for _ in range(100):
                if os.path.ismount(mount):
                    break
                assert proc.poll() is None
                time.sleep(.05)
            assert os.path.ismount(mount)
            exercise(mount, stage)
        finally:
            if os.path.ismount(mount):
                subprocess.run(["fusermount3", "-u", mount], check=True)
            assert proc.wait(timeout=10) == 0


if __name__ == "__main__":
    main()
