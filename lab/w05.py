"""Alpha acceptance. Run exclusively under s3.sh w05 in a temporary RustFS lab."""
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from write_contract import bucket, client, put, read

assert os.getuid() != 0
env = dict(os.environ, AWS_ACCESS_KEY_ID=os.environ["READER"],
           AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"], AWS_EC2_METADATA_DISABLED="true")
events = open("/counts/events", encoding="ascii")
events.seek(0, 2)


def audit():
    time.sleep(.025)
    rows = [line.split() for line in events]
    assert all(len(row) == 6 for row in rows)
    return rows


def args(mount, stage):
    return ["/client", "mount", bucket, str(mount), "--endpoint", "http://127.0.0.1:9080",
            "--allow-http", "--experimental-read-write", "--staging-dir", str(stage)]


@contextmanager
def session(dirty=False, readonly=False, binary="/client", stderr=None, stage_parent=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        mount, stage = root / "mnt", root / "stage"
        if stage_parent is not None:
            stage = Path(stage_parent) / root.name
        mount.mkdir()
        cmd = args(mount, stage)
        cmd[0] = binary
        if readonly:
            cmd = cmd[:-3] + ["--read-only"]
        proc = subprocess.Popen(cmd, env=env, stderr=stderr)
        try:
            for _ in range(300):
                if os.path.ismount(mount):
                    break
                assert proc.poll() is None
                time.sleep(.05)
            assert os.path.ismount(mount)
            yield mount, stage, proc
        finally:
            if os.path.ismount(mount):
                subprocess.run(["fusermount3", "-u", mount], check=True)
            assert proc.wait(timeout=20) == int(dirty)
            assert stage.exists() == dirty


def bench(route=None):
    for size in [4096, 1 << 20, 64 << 20]:
        model = bytearray(size)
        assert put("bench", bytes(model)) == 200
        with session() as (mnt, stage, proc):
            audit()
            for i in range(33 if route else 20):
                peaks = [0]
                stop = threading.Event()

                def sample():
                    while not stop.is_set():
                        try:
                            used = sum(p.stat().st_blocks * 512 for p in stage.iterdir())
                            peaks[0] = max(peaks[0], used)
                        except FileNotFoundError:
                            pass
                        stop.wait(.002)

                thread = threading.Thread(target=sample)
                thread.start()
                try:
                    start = time.perf_counter_ns()
                    with (mnt / "bench").open("r+b", buffering=0) as f:
                        pos = (i * 7919) % size
                        model[pos] = i + 1
                        opened = time.perf_counter_ns()
                        assert os.pwrite(f.fileno(), bytes([i + 1]), pos) == 1
                        written = time.perf_counter_ns()
                        os.fsync(f.fileno())
                        synced = time.perf_counter_ns()
                        time.sleep(.006)
                finally:
                    stop.set()
                    thread.join()
                rows = audit()
                assert all(int(r[1]) < 300 for r in rows), rows[-3:]
                received = sum(int(r[3]) for r in rows if r[1] == "206")
                sent = [int(r[2]) for r in rows if r[0] == "PUT"]
                assert received == size and sent == [size], (received, sent, size)
                assert read("bench") == model and peaks[0] >= size
                status = Path(f"/proc/{proc.pid}/status").read_text()
                extra = dict(route=route, run=bucket, warmup=i < 3) if route else {}
                print(json.dumps(dict(**extra, size=size, rep=i, open_ms=(opened-start)/1e6,
                                      write_ms=(written-opened)/1e6, sync_ms=(synced-written)/1e6,
                                      download=received, upload=sent[0], requests=len(rows),
                                      http_bytes=sum(int(r[4])+int(r[5]) for r in rows),
                                      disk_bytes=peaks[0], rss_kib=int(status.split("VmHWM:")[1].split()[0]))))


def denied(action, code):
    try:
        action()
    except OSError as err:
        assert err.errno == code, err
    else:
        raise AssertionError(f"expected errno {code}")


def matrix():
    assert put("doc", b"first\n") == 200
    with tempfile.TemporaryDirectory() as tmp:
        cmd = args(tmp, Path(tmp) / "stage")
        for extra in [[], ["--experimental-read-write"], ["--staging-dir", "stage"],
                      ["--read-only", *cmd[-3:]]]:
            assert subprocess.run(cmd[:-3]+extra, env=env, capture_output=True, timeout=5).returncode
        assert not audit()
    with session(readonly=True) as (m, _, _):
        assert (m / "doc").read_bytes() == b"first\n"
        denied(lambda: (m / "doc").write_bytes(b"changed"), errno.EROFS)
        denied(lambda: (m / "new").touch(), errno.EROFS)
        denied(lambda: (m / "doc").unlink(), errno.EROFS)
    rows = audit()
    assert rows and all(r[0] in ("GET", "HEAD") for r in rows)
    print("PASS missing or conflicting modes rejected offline, read-only with write credentials sent no mutations")
    cases = dict(user=dict(Metadata={"test": "keep"}), tags=dict(Tagging="tier=lab"),
                 content=dict(ContentType="text/plain"), cache=dict(CacheControl="no-cache"),
                 encoding=dict(ContentEncoding="identity"), language=dict(ContentLanguage="fr"),
                 disposition=dict(ContentDisposition="inline"),
                 expires=dict(Expires=datetime(2035, 1, 1, tzinfo=timezone.utc)))
    for key, kw in cases.items():
        assert put(key, b"protected", **kw) == 200
    with session() as (m, stage, _):
        for key, kw in cases.items():
            obj = m / key
            denied(lambda: obj.write_bytes(b"changed"), errno.EOPNOTSUPP)
            denied(obj.unlink, errno.EOPNOTSUPP)
            denied(lambda: (m / "doc").replace(obj), errno.EOPNOTSUPP)
            assert read(key) == b"protected"
            if key == "tags":
                assert client.get_object_tagging(Bucket=bucket, Key=key)["TagSet"] == [{"Key": "tier", "Value": "lab"}]
            else:
                head = client.head_object(Bucket=bucket, Key=key)
                assert all(head.get(k) == v for k, v in kw.items()), key
            print("PASS metadata", key)
        assert all(r[0] in ("GET", "HEAD") for r in audit())
        doc = m / "doc"
        doc.chmod(0o640)
        os.utime(doc, (1600000000, 1600000000))
        assert doc.stat().st_mtime == 1600000000 and doc.stat().st_mode & 0o777 == 0o640
        print("PASS mode and mtime visible in mount")
        vim = ["vim", "-Nu", "NONE", "-i", "NONE", "-es", "-c", "set directory=. backupdir=. backupskip= backupcopy=yes fsync"]
        subprocess.run(vim + ["-c", "call setline(1, 'second')", "-c", "preserve", "-c", "wq", "doc"],
                       cwd=m, check=True, timeout=20)
        assert read("doc") == b"second\n"
        assert not any(p.name.startswith(".doc.sw") for p in m.iterdir())
        print("PASS Vim swap preserve and cleanup")
    with session(dirty=True) as (m, stage, _):
        doc = m / "doc"
        assert doc.read_bytes() == b"second\n"
        assert doc.stat().st_mode & 0o777 == 0o600 and doc.stat().st_mtime != 1600000000
        result = subprocess.run(["vim", "-Nu", "NONE", "-i", "NONE", "-n", "-es", "-V1",
                                 "-c", "call setline(1, 'local')", "-c", "w! content", "-c", "qa!", "doc"],
                                cwd=m, capture_output=True, timeout=20)
        assert result.returncode and b"Error" in result.stderr and read("content") == b"protected"
        print("PASS Vim reports protected destination error")
        fd = os.open(doc, os.O_RDWR)
        os.pwrite(fd, b"X", 0)
        client.put_object_tagging(Bucket=bucket, Key="doc", Tagging={"TagSet": [{"Key": "late", "Value": "1"}]})
        denied(lambda: os.fsync(fd), errno.EOPNOTSUPP)
        denied(lambda: os.close(fd), errno.EOPNOTSUPP)
        assert read("doc") == b"second\n"
        assert any(p.read_bytes() == b"Xecond\n" for p in stage.glob("*.data"))
        print("PASS tag added after open blocks save and keeps draft")


if __name__ != "__main__":
    pass
elif sys.argv[1] == "matrix":
    matrix()
elif sys.argv[1] in ("versioned", "suspended", "unknown"):
    mode = sys.argv[1]
    if mode == "unknown":
        assert client.list_objects_v2(Bucket=bucket)["KeyCount"] == 0
    else:
        assert client.get_bucket_versioning(Bucket=bucket)["Status"] == ("Enabled" if mode == "versioned" else "Suspended")
    with tempfile.TemporaryDirectory() as tmp:
        res = subprocess.run(args(tmp, Path(tmp).parent / "unused-stage"), env=env, timeout=10, capture_output=True)
        expected = b"cannot verify bucket versioning" if mode == "unknown" else b"versioned or suspended"
        assert res.returncode and expected in res.stderr, res.stderr
        rows = audit()
        assert rows and all(r[0] in ("GET", "HEAD") for r in rows)
        print("PASS", mode, "bucket refused before mutation")
elif sys.argv[1] == "w10":
    bench(os.environ["BENCH_ROUTE"])
elif sys.argv[1] == "bench":
    bench()
else:
    raise ValueError("unknown W05 phase")
