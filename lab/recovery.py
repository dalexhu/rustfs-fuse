"""Process crashes, IAM changes and lost replies in the disposable RustFS lab."""
from contextlib import contextmanager, suppress
import errno
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import multiprocessing
import signal
import time

from lab_routes import port
from write_contract import bucket, put, read

assert os.getuid() != 0
env = dict(os.environ, AWS_ACCESS_KEY_ID=os.environ["READER"],
           AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"], AWS_EC2_METADATA_DISABLED="true")


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def forward(self):
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        fault = state.fault
        if self.command == "PUT":
            state.attempted += 1
        if self.command in ("PUT", "DELETE"):
            state.mutations += 1
        if fault == ("race", self.command):
            assert put("doc", b"external") == 200
        if fault == ("before", self.command):
            os.kill(state.pid, signal.SIGKILL)
            return
        if fault == ("disconnect", self.command):
            return
        if self.command == "PUT":
            state.forwarded += 1
        conn = http.client.HTTPConnection("127.0.0.1", state.backend, timeout=15)
        try:
            conn.request(self.command, self.path, data or None, dict(self.headers, Connection="close"))
            res = conn.getresponse()
            body = res.read()
            if self.command == "PUT" and 200 <= res.status < 300:
                state.committed += 1
                if fault == ("lost", "PUT"):
                    return
            if fault == ("after", self.command):
                assert 200 <= res.status < 300
                os.kill(state.pid, signal.SIGKILL)
                return
            if fault == ("timeout", self.command):
                assert res.status == 200
                time.sleep(12)
                return
            self.send_response_only(res.status)
            for k, v in res.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                    self.send_header(k, v)
            self.send_header("Content-Length", res.getheader("Content-Length", str(len(body))))
            self.end_headers()
            with suppress(BrokenPipeError):
                self.wfile.write(body)
        finally:
            conn.close()

    do_HEAD = do_GET = do_PUT = do_DELETE = forward


server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
ctx = multiprocessing.get_context("fork")
manager = ctx.Manager()
state = manager.Namespace()
state.fault = None
state.mutations = 0
state.backend = port("MOUNT")
state.attempted = state.forwarded = state.committed = 0
proxy = ctx.Process(target=server.serve_forever, daemon=True)
proxy.start()
endpoint = f"http://127.0.0.1:{server.server_port}"


def handshake(step):
    Path("/tmp/request-" + step).touch()
    for _ in range(150):
        if Path("/tmp/done-" + step).exists():
            return
        time.sleep(.1)
    raise AssertionError(step)


@contextmanager
def session(root, clean=False):
    mount = root / "mnt"
    mount.mkdir(exist_ok=True, parents=True)
    stage = root / "stage"
    state.fault = None
    proc = subprocess.Popen(["/client", "mount", bucket, mount, "--endpoint", endpoint, "--allow-http",
                             "--experimental-read-write", "--staging-dir", stage], env=env)
    server.proc = proc
    state.pid = proc.pid
    try:
        for _ in range(200):
            if os.path.ismount(mount):
                break
            assert proc.poll() is None
            time.sleep(.05)
        assert os.path.ismount(mount)
        yield mount
    finally:
        state.fault = None
        subprocess.run(["fusermount3", "-uz", mount], check=True)
        code = proc.wait(timeout=10)
        state.exit_code = code
        assert (code == 0) == clean, code


def export(root, online=True, expect=0, name="out", scope=bucket):
    out = root / name
    before = state.mutations
    args = ["/client", "recover", "--staging-dir", root / "stage", "--export-dir", out]
    if online:
        args += ["--endpoint", endpoint, "--allow-http", "--bucket", scope]
    proc = subprocess.run(args, capture_output=True, env=env, timeout=20)
    assert proc.returncode == expect, (proc.stdout, proc.stderr)
    assert before == state.mutations
    if not proc.stdout:
        return None
    status = json.loads(proc.stdout)
    data = (out / f"{status['id']}.data").read_bytes()
    assert hashlib.sha256(data).hexdigest() == status["export_sha256"]
    assert out.stat().st_mode & 0o777 == 0o700
    return status, data


def attempt(action, code=None):
    try:
        action()
    except OSError as e:
        if code is not None:
            assert e.errno == code, e
        return e.errno
    else:
        raise AssertionError("operation unexpectedly succeeded")


def run():
    assert put("doc", b"old") == 200
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        with session(root) as m:
            export(root, expect=1, name="busy")
            fd = os.open(m / "doc", os.O_WRONLY | os.O_TRUNC)
            os.write(fd, b"pending")
            handshake("revoke")
            try:
                attempt(lambda: os.fsync(fd), errno.EACCES)
            finally:
                attempt(lambda: os.close(fd), errno.EACCES)
            handshake("grant")
        status, data = export(root)
        assert (status["phase"], status["target"], data) == ("rejected", "base_present", b"pending")
        assert read("doc") == b"old"
        print("PASS active lock and actual permission withdrawal")

    for fault, phase, target in [
            ("local", "editing", "base_present"), ("before", "sending", "base_present"),
            ("after", "sending", "bytes_match"), ("disconnect", "sending", "base_present"),
            ("timeout", "sending", "bytes_match"), ("conflict", "conflict", "different"),
            ("race", "conflict", "different")]:
        assert put("doc", b"old") == 200
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with session(root) as m:
                fd = os.open(m / "doc", os.O_RDWR | os.O_TRUNC)
                assert os.write(fd, b"edited") == 6
                if fault == "local":
                    server.proc.kill()
                    server.proc.wait(timeout=5)
                else:
                    if fault == "conflict":
                        assert put("doc", b"external") == 200
                    state.fault = (fault, "PUT")
                    attempt(lambda: os.fsync(fd))
                with suppress(OSError):
                    os.close(fd)
            assert export(root, False, name="offline")[1] == b"edited"
            export(root, expect=1, name="wrong", scope="another-bucket")
            status, data = export(root)
            assert (status["phase"], status["target"], data) == (phase, target, b"edited"), status
            export(root, expect=1)
            expected = {"different": b"external", "base_present": b"old", "bytes_match": b"edited"}[target]
            assert read("doc") == expected
            if fault == "local":
                with session(root / "restart", clean=True) as m:
                    with (m / "recovered").open("xb") as copy:
                        copy.write(next((root / "out").glob("*.data")).read_bytes())
                        copy.flush()
                        os.fsync(copy.fileno())
                assert read("recovered") == b"edited" and read("doc") == b"old"
                print("PASS explicit restore under new name after remount")
            if fault == "after":
                with session(root / "restart", clean=True) as m:
                    assert (m / "doc").read_bytes() == expected
                next((root / "stage").glob("*.data")).write_bytes(b"corrupt")
                assert export(root, expect=1, name="damaged")[0]["target"] == "damaged"
            print("PASS", fault, phase, target)

    assert put("doc", b"unchanged") == 200
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        with session(root) as m:
            fd = os.open(m / "doc", os.O_RDWR)
            os.write(fd, b"unchanged")
            state.fault = ("before", "PUT")
            attempt(lambda: os.fsync(fd))
            with suppress(OSError):
                os.close(fd)
        status, data = export(root)
        assert status["target"] == "bytes_match" and status["phase"] == "sending"
        print("PASS equal bytes do not prove PUT success")

    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        with session(root) as m:
            state.fault = ("race", "DELETE")
            attempt(lambda: (m / "doc").rename(m / "backup-race"), errno.EIO)
        status, data = export(root)
        assert status["phase"] == "cleanup" and status["source"] == "different"
        assert read("doc") == b"external" and read("backup-race") == data == b"unchanged"
        print("PASS concurrent source change during rename cleanup")

    for moment in ("before", "after"):
        assert put("doc", b"backup") == 200
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with session(root) as m:
                state.fault = (moment, "DELETE")
                attempt(lambda: (m / "doc").rename(m / ("doc~" + moment)))
            status, data = export(root)
            assert status["phase"] == "cleanup" and status["target"] == "confirmed_match", status
            assert status["source"] == ("base_present" if moment == "before" else "absent")
            assert data == read("doc~" + moment) == b"backup"
            print("PASS backup rename", moment, "source delete", status["source"])

    assert put("doc", b"intact") == 200
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        with session(root) as m:
            state.fault = ("after", "DELETE")
            attempt(lambda: (m / "doc").unlink())
        status, data = export(root)
        assert status["phase"] == "deleting" and status["target"] == "absent" and data == b"intact"
        print("PASS lost delete response, original exported")
    assert put("doc", b"intact") == 200
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        with session(root) as m:
            fd = os.open(m / "doc", os.O_WRONLY | os.O_TRUNC)
            os.write(fd, b"latest")
            os.fsync(fd)
            server.proc.kill()
            server.proc.wait(timeout=5)
            with suppress(OSError):
                os.close(fd)
        assert read("doc") == b"latest"
        with session(root / "restart", clean=True) as m:
            assert (m / "doc").read_bytes() == b"latest"
        print("PASS crash after confirmed fsync and restart")
    assert put("doc", b"intact") == 200
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        with session(root) as m:
            fd = os.open(m / "doc", os.O_WRONLY | os.O_TRUNC)
            os.write(fd, b"changed")
            assert put("doc/child", b"prefix") == 200
            attempt(lambda: os.close(fd), errno.ESTALE)
        assert export(root)[0]["phase"] == "conflict" and read("doc") == b"intact"
        from write_contract import client
        client.delete_object(Bucket=bucket, Key="doc/child")
        print("PASS concurrent prefix blocks publish")

    with tempfile.TemporaryDirectory(dir="/scratch") as d:
        root = Path(d)
        with session(root) as m:
            fd = os.open(m / "doc", os.O_WRONLY | os.O_TRUNC)
            assert os.write(fd, b"partial") == 7
            fill = root / "fill"
            with fill.open("wb", buffering=0) as f:
                with suppress(OSError):
                    for _ in range(64):
                        f.write(bytes(65536))
            assert os.statvfs(root).f_bavail == 0
            attempt(lambda: os.pwrite(fd, b"x", 1 << 20), errno.ENOSPC)
            attempt(lambda: os.close(fd), errno.ENOSPC)
            fill.unlink()
        assert read("doc") == b"intact"
        assert export(root)[1] == b"partial"
        print("PASS actual tmpfs ENOSPC")


def shutdown():
    proxy.terminate()
    proxy.join()
    server.server_close()

    manager.shutdown()


if __name__ == "__main__":
    try:
        run()
    finally:
        shutdown()
