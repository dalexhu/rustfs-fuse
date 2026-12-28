"""Drop replies or stop only this test's one-request SDK subprocess."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from lab_routes import port
from w17 import (args, bucket, copy, emit, finish, first, last, layout, part, pending,
                 put, send, small, tag_of, upload, verify)


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def forward(self):
        s = self.server
        s.calls += 1
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if s.fault == "embedded":
            result = b"<Error><Code>InternalError</Code><Message>lab</Message></Error>"
            self.send_response_only(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)
            s.code = 200
            return
        backend = port("WRITER", "A" if layout == "D1" else None)
        with closing(HTTPConnection("127.0.0.1", backend, timeout=20)) as c:
            c.request(self.command, self.path, body or None, dict(self.headers, Connection="close"))
            resp = c.getresponse()
            result = resp.read()
            s.code = resp.status
            if s.fault == "kill":
                s.child.kill()
                return
            if s.fault == "lost":
                return
            self.send_response_only(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in ("connection", "content-length", "transfer-encoding"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)

    do_PUT = do_POST = do_DELETE = forward


def writer(work, endpoint):
    record = json.loads((work/"intent").read_text())
    key, uid, tag, step = [record[k] for k in ("key", "uid", "tag", "step")]
    node = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1",
                        aws_access_key_id=os.environ["READER"], aws_secret_access_key=os.environ["READER_SECRET"],
                        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 0}))
    try:
        if step == "copy":
            r = copy(node, key, uid, tag)
        elif step == "upload":
            r = send(node, key, uid, (work/"draft").read_bytes()[part:])
        elif step == "finish":
            r = finish(node, key, uid, tag, record["parts"])
        else:
            assert step == "abort"
            node.abort_multipart_upload(**args(key), UploadId=uid)
            print("ok")
            return
        print("ok" if r[0] == 200 and r[2] and not r[1] else r[1] or "missing-tag")
    except ClientError as err:
        print(err.response["Error"]["Code"])
    except BotoCoreError:
        print("transport")


def persist(path, payload):
    with path.open("xb") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())


def interrupt(step, fault):
    key = f"stop-{step}-{fault}"
    old = put(first, key, small)
    draft = small[:part] + b"edit"
    expected = small
    with tempfile.TemporaryDirectory() as tmp, upload(first, key) as uid:
        work = Path(tmp)
        bits = []
        if step != "copy":
            bits.append(tag_of(copy(first, key, uid, old)))
        if step in ("finish", "abort"):
            bits.append(tag_of(send(first, key, uid, draft[part:])))
        persist(work/"draft", draft)
        record = dict(key=key, uid=uid, tag=old, step=step, parts=bits)
        persist(work/"intent", json.dumps(record).encode())
        if fault == "conflict":
            expected = b"x" + small[1:]
            put(last, key, expected)
        with HTTPServer(("127.0.0.1", 0), Relay) as server:
            server.fault, server.calls, server.code = fault, 0, None
            url = f"http://127.0.0.1:{server.server_port}"
            with subprocess.Popen([sys.executable, "-B", __file__, tmp, url], stdout=subprocess.PIPE,
                                  text=True, stderr=subprocess.DEVNULL) as child:
                server.child = child
                thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
                thread.start()
                try:
                    stdout, _ = child.communicate(timeout=40)
                finally:
                    server.shutdown()
                    thread.join()
                assert server.calls == 1 and server.code, "unexpected retry or no request"
                assert child.returncode == (-signal.SIGKILL if fault == "kill" else 0)
                observed = "killed" if fault == "kill" else stdout.strip()
        if fault == "conflict":
            if step in ("copy", "finish"):
                assert observed == "PreconditionFailed" and server.code == 412
            else:
                assert observed == "ok"
        elif fault == "embedded":
            assert observed == "InternalError", observed
        else:
            assert observed == ("transport" if fault == "lost" else "killed")
            if step == "finish":
                expected = draft
        assert server.code == (412 if fault == "conflict" and step in ("copy", "finish")
                               else 204 if step == "abort" else 200)
        assert (work/"draft").read_bytes() == draft and json.loads((work/"intent").read_text()) == record
        outstanding = int((key, uid) in pending())
        tag = last.head_object(**args(key))["ETag"]
    emit("fault", step=step, fault=fault, backend=None if fault=="embedded" else server.code,
         result=observed, attempts=server.calls, outstanding=outstanding,
         draft=sha256(draft).hexdigest(), reads=verify(key, tag, expected))


def inject():
    for step in ("copy", "upload", "finish", "abort"):
        for fault in ("conflict", "lost", "kill"):
            interrupt(step, fault)
        if step in ("copy", "finish"):
            interrupt(step, "embedded")


if __name__ == "__main__":
    writer(Path(sys.argv[1]), sys.argv[2])
