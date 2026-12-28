"""Observe both keys immediately before forwarding the source DELETE."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from lab_routes import port
from rust_editor import session
from write_contract import read


class Observer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def forward(self):
        if self.command == "DELETE":
            self.server.snapshots.append((read("source"), read("destination")))
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        conn = HTTPConnection("127.0.0.1", port("MOUNT"), timeout=15)
        try:
            conn.request(self.command, self.path, data or None, dict(self.headers, Connection="close"))
            response = conn.getresponse()
            body = response.read()
            self.send_response_only(response.status)
            for key, value in response.getheaders():
                if key.lower() not in ("transfer-encoding", "connection", "content-length"):
                    self.send_header(key, value)
            self.send_header("Content-Length", response.getheader("Content-Length", str(len(body))))
            self.end_headers()
            self.wfile.write(body)
        finally:
            conn.close()

    do_HEAD = do_GET = do_PUT = do_DELETE = forward


with TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Observer) as server:
    server.snapshots = []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        mount = Path(tmp) / "mount"
        mount.mkdir()
        with session(mount, Path(tmp) / "stage", observer=server.server_port):
            src, dst = mount / "source", mount / "destination"
            dst.write_bytes(b"previous")
            src.write_bytes(b"saved")
            assert (read("source"), read("destination")) == (b"saved", b"previous")
            src.replace(dst)
            assert server.snapshots == [(b"saved", b"saved")], server.snapshots
            assert (read("source"), read("destination")) == (None, b"saved")
        print("PASS rename before DELETE both keys contain saved bytes, after DELETE only destination")
    finally:
        server.shutdown()
        thread.join()
