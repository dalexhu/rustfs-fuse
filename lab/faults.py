"""T19: fault injection on the reader's loopback path only."""
from contextlib import closing
import errno
import http.client
import os
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        fault = None
        if self.headers.get("Range"):
            fault = self.server.fault
            self.server.requests += 1
            self.server.started.set()
        if isinstance(fault, int):
            self.send_response(fault)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if fault == "timeout":
            time.sleep(12)
            return
        if fault == "inflight":
            time.sleep(0.5)
        with closing(http.client.HTTPConnection("127.0.0.1", 9000, timeout=5)) as backend:
            backend.request(self.command, self.path, headers=dict(self.headers))
            res = backend.getresponse()
            self.send_response_only(res.status)
            for key, value in res.getheaders():
                if key.lower() not in ("connection", "transfer-encoding"):
                    self.send_header(key, value)
            self.send_header("Connection", "close")
            self.end_headers()
            body = res.read()
            if self.command != "HEAD":
                self.wfile.write(body[:1] if fault == "cut" else body)

    do_HEAD = do_GET


def inject(server, path):
    cases = [(403, errno.EACCES, 1), (404, errno.ESTALE, 1),
             (429, errno.EAGAIN, 2), (500, errno.EIO, 2), (503, errno.EIO, 2),
             ("cut", errno.EIO, 2), ("timeout", errno.ETIMEDOUT, 1)]
    for fault, expected, attempts in cases:
        with path.open("rb", buffering=0) as f:
            server.fault = fault
            server.requests = 0
            start = time.monotonic()
            try:
                os.pread(f.fileno(), 32, 0)
            except OSError as exc:
                elapsed = time.monotonic()-start
                print(fault, errno.errorcode[exc.errno], server.requests, round(elapsed, 3))
                assert exc.errno == expected and server.requests == attempts
                assert elapsed < 12
            else:
                raise AssertionError(fault)
            finally:
                server.fault = None
        with path.open("rb", buffering=0) as f:
            assert len(f.read(32)) == 32


def unmount(root, lazy=False):
    subprocess.run(["fusermount3", "-uz" if lazy else "-u", root], check=True, timeout=5)


def cycle(server, root, i):
    env = dict(os.environ, AWS_ACCESS_KEY_ID=os.environ["READER"],
               AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"], RUSTFS_FUSE_LAB_STATS="1")
    proc = subprocess.Popen(["/fixtures/rustfs-fuse", "mount", os.environ["BUCKET"],
                             root, "--endpoint", f"http://127.0.0.1:{server.server_port}",
                             "--read-only", "--allow-http"], env=env,
                            stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(300):
            if os.path.ismount(root):
                break
            assert proc.poll() is None
            time.sleep(.02)
        assert os.path.ismount(root)
        path = root / "plain"
        assert "plain" in os.listdir(root)
        if i == 1:
            inject(server, path)
        with path.open("rb", buffering=0) as f:
            expected = f.read(32)
            assert len(expected) == 32
        base = Path(f"/proc/{proc.pid}")
        fds = len(list((base / "fd").iterdir()))
        threads = len(list((base / "task").iterdir()))
        rss = next(int(row.split()[1]) for row in (base/"status").read_text().splitlines()
                   if row.startswith("VmRSS:"))
        t = time.monotonic()
        if i == 20:
            server.fault = "inflight"
            server.started.clear()
            with ThreadPoolExecutor(1) as pool, path.open("rb", buffering=0) as f:
                read = pool.submit(f.read, 32)
                assert server.started.wait(3) and not read.done()
                unmount(root, lazy=True)
                assert not os.path.ismount(root)
                assert read.result(timeout=3) == expected
            server.fault = None
        elif i % 2:
            unmount(root)
        else:
            proc.terminate()
        assert proc.wait(timeout=5) == 0 and not os.path.ismount(root)
        stats, = (row for row in proc.stderr.read().splitlines() if row.startswith("destroy "))
        print(i, "fd", fds, "threads", threads, "rss_kib", rss, stats,
              "exit_ms", round((time.monotonic()-t)*1000, 1))
        totals = dict(word.split("=") for word in stats.split()[1:])
        assert all(totals[k] == "0" for k in ("files", "dirs", "tasks", "outstanding_dirs"))
        assert int(totals["outstanding_files"]) <= int(i == 20)
    finally:
        if os.path.ismount(root):
            unmount(root, lazy=True)
        if proc.poll() is None:
            proc.kill()
            proc.wait()


assert os.getuid() != 0
with ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as server, tempfile.TemporaryDirectory() as d:
    server.fault = None
    server.requests = 0
    server.started = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for cycle_number in range(1,21):
            cycle(server, Path(d), cycle_number)
    finally:
        server.shutdown()
