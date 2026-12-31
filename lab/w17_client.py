"""Opt-in FUSE experiment in the isolated W09 worker only."""
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import errno
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
import threading
import time

from lab_routes import port
from rust_editor import fails, session as retained
from w05 import env, events, session
from itertools import permutations
from write_contract import bucket, client, put, read, status

if not __debug__ or os.getuid() == 0:
    raise SystemExit("requires assertions and unprivileged worker")
PART = 8 << 20
BASE = "/tmp/rustfs-fuse-v0.2.0-alpha.2-linux-x86_64/rustfs-fuse"


class Lost(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.calls += 1
        with closing(HTTPConnection("127.0.0.1", port("MOUNT"), timeout=15)) as conn:
            data = self.rfile.read(int(self.headers["Content-Length"]))
            conn.request("POST", self.path, data, dict(self.headers, Connection="close"))
            response = conn.getresponse()
            response.read()
            self.server.code = response.status
        # Close without forwarding a response.


class SlowCopy(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_PUT(self):
        assert self.headers["x-amz-copy-source-range"]
        assert int(self.headers.get("content-length", "0")) == 0
        with closing(HTTPConnection("127.0.0.1", port("MOUNT"), timeout=15)) as conn:
            conn.request("PUT", self.path, b"", dict(self.headers, Connection="close"))
            response = conn.getresponse()
            data = response.read()
            time.sleep(.15)
            self.send_response(response.status)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/xml")
            self.end_headers()
            self.wfile.write(data)


def slow_copies():
    from w17_client_check import verify_window

    with ThreadingHTTPServer(("127.0.0.1", 9092), SlowCopy) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            env["RFF_WINDOW_TRACE"] = "1"
            original = bytes(8*PART)
            assert put("slow", original) == 200
            with TemporaryFile() as trace:
                with session(stderr=trace) as (mnt, _, _):
                    with (mnt/"slow").open("r+b", buffering=0) as f:
                        # Put the dirty upload last. The same burst must not
                        # cause two consecutive reductions.
                        offset = 7*PART
                        assert os.pwrite(f.fileno(), b"x", offset) == 1
                        start = time.monotonic_ns()
                        os.fsync(f.fileno())
                        elapsed = time.monotonic_ns()-start
                trace.seek(0)
                window, = [json.loads(line[7:]) for line in trace if line.startswith(b"window ")]
            verify_window(dict(feedback=2, offset=offset, sync_ns=elapsed, window=window))
            assert [e[2] for e in window] == [2]*4+[1]*4
            assert [e[3] for e in window] == [4,3,2,2,2,1,1,1]
            assert read("slow") == original[:offset]+b"x"+original[offset+1:]
            check_pending()
            print("PASS delayed copy backoff", json.dumps(window))
        finally:
            server.shutdown()
            thread.join()


def collect(expect_probe=False, measure_parts=False):
    time.sleep(.025)
    upload = copied = download = calls = http = 0
    copies = []
    parts = []
    clean_ranges = []
    probes = 0
    for line in events:
        method, code, length, body, request, response, _, bounds, end, duration = line.split()
        if method=="GET" and code=="304":
            probes += 1
            assert int(body)==0
        else:
            assert 200 <= int(code) < 300, (method, code)
        calls += 1
        http += int(request) + int(response)
        if code == "206":
            download += int(body)
        if measure_parts and method=="PUT":
            stop=int(end.replace(".",""))
            parts.append((stop-int(duration.replace(".","")),stop))
        if bounds.startswith("bytes="):
            lo, hi = map(int, bounds[6:].split("-"))
            copied += hi-lo+1
            clean_ranges.append([lo,hi+1])
            finish = int(end.replace(".", ""))
            copies.append((finish - int(duration.replace(".", "")), finish))
        elif method == "PUT":
            upload += int(length)
    assert probes == int(expect_probe)
    # Nginx logs millisecond intervals. Ignore touching endpoints and
    # sub-millisecond requests. Count only overlapping clean copies.
    overlap = max((sum(a <= start < b for a,b in copies) for start,_ in copies), default=0)
    extra={}
    if measure_parts:
        if os.getenv("W17_SMART")=="interior":
            extra["bounds"]=sorted(clean_ranges)
        assert len(parts)==len(copies)+1
        extra["part_peak"]=max(sum(a<=start<b for a,b in parts) for start,_ in parts)
    return dict(**extra,overlap=overlap, upload=upload, copied=copied, download=download, requests=calls, http=http)


def check_pending():
    r = client.list_multipart_uploads(Bucket=bucket)
    assert not r.get("Uploads") and not r.get("IsTruncated")


def safety():
    key = "tail"
    model = bytearray(2*PART+123)
    assert put(key, bytes(model)) == 200
    with session() as (mnt, _, _):
        with (mnt/key).open("r+b", buffering=0) as f:
            for offset, data, up in ((0, b"A", PART), (2*PART, b"B", 123), (PART-1, b"CD", 2*PART)):
                events.seek(0, 2)
                assert os.pwrite(f.fileno(), data, offset) == len(data)
                os.fsync(f.fileno())
                os.fsync(f.fileno())
                model[offset:offset+len(data)] = data
                totals = collect()
                assert totals["upload"] == up and totals["copied"] == len(model)-up, totals
                assert read(key) == model
                assert client.head_object(Bucket=bucket, Key=key)["ContentType"] == "application/octet-stream"
                check_pending()
            f.truncate(PART+1)
            os.fsync(f.fileno())
            totals = collect()
            assert totals["upload"] == PART+1 and totals["copied"] == 0
            assert read(key) == model[:PART+1]
    print("PASS repeated commits, clean sync, short tail, crossing, resize fallback")
    with HTTPServer(("127.0.0.1", 9091), Lost) as server:
        server.calls = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cases = [("conflict", errno.ESTALE), ("lost", errno.EIO)]
            if os.environ["W17_MODE"] == "smoke":
                # Reject the sixth part while siblings are in flight.
                cases.append(("late", errno.ESTALE))
            for name, code in cases:
                original = bytes(7*PART+2 if name == "late" else PART+2)
                assert put(name, original) == 200
                with TemporaryDirectory() as tmp:
                    mnt, stage = Path(tmp)/"mnt", Path(tmp)/"stage"
                    mnt.mkdir()
                    with retained(mnt, stage, dirty=True, observer=9080, quota=64):
                        fd = os.open(mnt/name, os.O_RDWR)
                        assert os.write(fd, b"B") == 1
                        fails(code, lambda: os.fsync(fd))
                        fails(code, lambda: os.close(fd))
                    record, = stage.glob("*.json")
                    intent = json.loads(record.read_bytes())
                    assert intent["version"] == 2
                    assert intent["multipart"]["step"] == ("completing" if name == "lost" else "aborted")
                    if name == "late":
                        assert len(intent["multipart"]["parts"]) == 5
                    from w16 import export
                    draft = b"B"+original[1:]
                    export(stage, draft)
                    assert read(name) == (draft if name == "lost" else original)
                    check_pending()
                    print("PASS", name, "journal and draft")
            assert server.calls == 1 and server.code == 200
        finally:
            server.shutdown()
            thread.join()


def bench():
    number = int(os.environ["W17_ROUND"])
    mode = os.environ["W17_MODE"]
    assert mode in ("full", "smoke")
    key = "bench"
    original = bytes(8*PART)
    for rep in range(33 if mode == "full" else 1):
        pos = (rep % 8)*PART + (42 + rep*7919) % PART
        model = bytearray(original)
        model[pos] = 120
        # All six orders occur five times in each measured round.
        order = list(permutations(("base", "parallel", "adaptive")))[(rep+3*number) % 6]
        for variant in order:
            if mode == "smoke" and variant != "adaptive":
                continue
            env["RUSTFS_FUSE_LAB_COPY"] = "w17-" + variant
            env["RFF_WINDOW_TRACE"] = "1"
            assert put(key, original) == 200
            with TemporaryFile() as trace:
                with session(binary=BASE if variant == "base" else "/client", stderr=trace) as (mnt, _, _):
                    time.sleep(.025)
                    events.seek(0, 2)
                    start = time.monotonic_ns()
                    with (mnt/key).open("r+b", buffering=0) as f:
                        assert os.pwrite(f.fileno(), b"x", pos) == 1
                        synced = time.monotonic_ns()
                        os.fsync(f.fileno())
                        done = time.monotonic_ns()
                    end = time.monotonic_ns()
                    traffic = collect()
                if variant == "adaptive":
                    trace.seek(0)
                    window, = [json.loads(line[7:]) for line in trace if line.startswith(b"window ")]
                    traffic["window"] = window
                    traffic["feedback"] = 2
            expected = len(original) if variant == "base" else PART
            assert traffic["download"] == len(original) and traffic["upload"] == expected, traffic
            assert traffic["copied"] == len(original)-expected
            assert read(key) == model
            check_pending()
            assert status(client.delete_object, Key=key) == 204
            print(json.dumps(dict(run=bucket, route=os.environ["BENCH_ROUTE"], round=number, rep=rep,
                                  variant=variant, offset=pos, ns=end-start, sync_ns=done-synced, **traffic)))


if __name__ == "__main__":
    safety()
    if os.environ["W17_MODE"] == "smoke":
        slow_copies()
    bench()
