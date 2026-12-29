"""Run only in an isolated W16 single-node lab with an empty test bucket."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
import socket
import subprocess
import tempfile
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Thread
import time

import w05
from write_contract import bucket, client, put, read


def namespace_conflict():
    keys = ("collision", "collision/child")
    for key in keys:
        assert put(key, b"x") == 200
    with tempfile.TemporaryDirectory() as tmp:
        mount = Path(tmp)/"mnt"
        mount.mkdir()
        result = subprocess.run(w05.args(mount, Path(tmp)/"drafts"), env=w05.env,
                                stderr=subprocess.PIPE, timeout=20)
        assert result.returncode and b'"collision/child"' in result.stderr
        assert not os.path.ismount(mount)
    for key in keys:
        client.delete_object(Bucket=bucket, Key=key)
    print("PASS namespace conflict identifies key")


def scan():
    keys = [f"scan/{i:04}-" + "x"*64 for i in range(600)]
    with ThreadPoolExecutor(8) as pool:
        assert all(code == 200 for code in pool.map(lambda k: put(k, b"x"), keys))
    seen = set()
    with w05.session() as (mount, _, _):
        with os.scandir(mount/"scan") as rows:
            for entry in rows:
                assert entry.name not in seen
                seen.add(entry.name)
                os.unlink(entry.path)
    left = client.list_objects_v2(Bucket=bucket, Prefix="scan/")["KeyCount"]
    print("scan deleted", len(seen), "remaining", left)
    assert len(seen) == len(keys) and left == 0


class Limited(BaseRequestHandler):
    """Throttle upload only, preserving the signed HTTP request and 100 Continue."""
    def handle(self):
        with socket.create_connection(("127.0.0.1", 9080)) as upstream:
            def pump(src, dst, slow):
                try:
                    while data := src.recv(65536):
                        if slow:
                            time.sleep(len(data)/5_000_000)
                        dst.sendall(data)
                except OSError:
                    pass
                finally:
                    try:
                        dst.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
            reader = Thread(target=pump, args=(upstream, self.request, False))
            reader.start()
            pump(self.request, upstream, True)
            reader.join()


@contextmanager
def throttled():
    with ThreadingTCPServer(("127.0.0.1", 0), Limited) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        original = w05.args
        def args(mount, stage):
            cmd = original(mount, stage)
            cmd[cmd.index("--endpoint")+1] = f"http://127.0.0.1:{server.server_address[1]}"
            return cmd
        w05.args = args
        try:
            yield
        finally:
            w05.args = original
            server.shutdown()
            thread.join()


def upload():
    body = b"x"*(64 << 20)
    assert put("slow", b"v1") == 200
    with throttled(), w05.session() as (mount, _, _):
        with (mount/"slow").open("wb", buffering=0) as fd:
            assert fd.write(body) == len(body)
            start = time.monotonic()
            try:
                os.fsync(fd.fileno())
            except OSError as e:
                print("fsync failed", e.errno, time.monotonic()-start)
                raise
            elapsed = time.monotonic()-start
            print("slow PUT seconds", elapsed)
            assert elapsed > 10
    assert read("slow") == body
    client.delete_object(Bucket=bucket, Key="slow")


if __name__ == "__main__":
    scan()
    upload()
    namespace_conflict()
    print("PASS streaming delete and slow conditional PUT")
