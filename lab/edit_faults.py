"""Drive failures only in the isolated per-run FUSE test bucket."""
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep

from lab_routes import port
from w05 import args, env
from w16 import export
from w17_client import PART, check_pending
from write_contract import bucket, client, put, read, status


class Fault(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", headers=()):
        self.send_response(code)
        for k,v in headers:
            if k.lower() in ("etag","content-type"):
                self.send_header(k,v)
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def intercept(self):
        state = self.server
        step = {"POST":"complete","DELETE":"abort","PUT":"copy" if
                self.headers.get("x-amz-copy-source-range") else "upload"}[self.command]
        state.calls.append(step)
        assert "uploadId=" in self.path
        body = self.rfile.read(int(self.headers.get("Content-Length","0")))
        if state.stage == "abort" and step == "copy":
            return self.reply(412)
        target = step == state.stage
        if state.middle and step=="copy":
            # Only inject into the prefix, keep the suffix a real peer request.
            target = target and self.headers["x-amz-copy-source-range"].startswith("bytes=0-")
        if target and state.fault == "reject":
            if step == "complete":
                # Race the real destination If-Match after the second guard.
                assert put(state.key,b"external") == 200
            else:
                state.code = 412
                return self.reply(412)
        with closing(HTTPConnection("127.0.0.1",port("MOUNT"),timeout=15)) as conn:
            conn.request(self.command,self.path,body,dict(self.headers,Connection="close"))
            r = conn.getresponse()
            data = r.read()
            if target:
                state.code = r.status
                if state.fault == "kill":
                    state.proc.kill()
                if state.fault != "reject":
                    return
            try:
                self.reply(r.status,data,r.getheaders())
            except (ConnectionResetError,BrokenPipeError):
                if state.fault != "kill":
                    raise

    do_POST = do_DELETE = do_PUT = intercept


def exercise(server, step, fault):
    key = "fault-"+step+"-"+fault
    original = bytes(4*PART)
    server.middle=os.getenv("W17_SMART_ORIG") in ("slots","interior")
    offset=PART if server.middle else 0
    if os.getenv("W17_SMART_ORIG")=="tail":
        offset=len(original)-4096
    if os.getenv("W17_SMART_ORIG")=="interior":
        offset=PART+(6<<20)+42
    draft = original[:offset]+b"x"+original[offset+1:]
    assert put(key, original) == 200
    check_pending()
    server.stage,server.fault,server.key = step,fault,key
    server.calls,server.code = [],None
    with TemporaryDirectory() as tmp:
        mount,stage = Path(tmp)/"mnt",Path(tmp)/"stage"
        mount.mkdir()
        proc = server.proc = subprocess.Popen(args(mount,stage),env=env)
        try:
            for _ in range(300):
                if os.path.ismount(mount):
                    break
                assert proc.poll() is None
                sleep(.05)
            assert os.path.ismount(mount)
            fd = os.open(mount/key,os.O_RDWR)
            try:
                assert os.pwrite(fd,b"x",offset)==1
                try:
                    os.fsync(fd)
                except OSError as error:
                    code = error.errno
                else:
                    raise AssertionError("unexpected success")
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
        finally:
            if fault=="kill" and proc.poll() is None and server.code:
                proc.wait(timeout=10)
            if os.path.ismount(mount) or " - fuse" in Path("/proc/self/mountinfo").read_text():
                subprocess.run(["fusermount3","-uz" if fault=="kill" else "-u",mount],check=True)
            try:
                rc = proc.wait(timeout=15)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        assert rc == (-9 if fault=="kill" else 1)
        copies=server.calls.count("copy")
        if server.middle:
            assert copies in ((1,2) if step=="copy" and fault=="kill" else (2,)),server.calls
        else:
            assert copies<=1
        assert server.calls.count(step)==(copies if step=="copy" else 1)
        assert all(server.calls.count(k)<=1 for k in set(server.calls)-{"copy"})
        assert server.code == (412 if fault=="reject" else 204 if step=="abort" else 200), (step,server.code)
        progress = json.loads(next(stage.glob("*.json")).read_bytes())["multipart"]
        expected = ("aborting" if step=="abort" else "completing" if step=="complete" and fault!="reject"
                    else "parts" if fault=="kill" else "aborted")
        assert progress["step"]==expected, (step,fault,progress["step"])
        export(stage,draft)
        outcome = "original" if step!="complete" else "external" if fault=="reject" else "draft"
        assert read(key)=={"draft":draft,"original":original,"external":b"external"}[outcome]
        pending = client.list_multipart_uploads(Bucket=bucket)
        assert not pending.get("IsTruncated")
        uploads = pending.get("Uploads",[])
        leftover = (step in ("upload","copy") and fault=="kill") or (step=="abort" and fault=="reject")
        assert len(uploads)==int(leftover)
        if leftover:
            item, = uploads
            assert item["Key"]==key and item["UploadId"]==progress["upload_id"]
            from orphan import from_export
            inode = int(next(stage.glob("*.json")).stem)
            args_cleanup = client, bucket, key, stage, stage.parent/"out", inode
            # A different upload for the same object must survive reconciliation.
            other = client.create_multipart_upload(Bucket=bucket,Key=key)["UploadId"]
            assert other != item["UploadId"]
            assert from_export(*args_cleanup) == "pending"
            assert from_export(*args_cleanup,apply=True) == "cleared"
            assert from_export(*args_cleanup,apply=True) == "absent"
            remaining = client.list_multipart_uploads(Bucket=bucket)
            assert not remaining.get("IsTruncated")
            assert [(u["Key"],u["UploadId"]) for u in remaining["Uploads"]]==[(key,other)]
            assert status(client.abort_multipart_upload,Key=key,UploadId=other)==204
            assert read(key)==original
        check_pending()
        assert status(client.delete_object,Key=key)==204
        print("PASS fault",step,fault,code,expected,outcome,int(leftover),flush=True)


if __name__=="__main__":
    assert __debug__ and bucket.startswith("rff-") and os.getuid()!=0
    env["RUSTFS_FUSE_LAB_COPY"]="w17-dsync"
    from w17_smart import compact_edges
    os.environ["W17_SMART"]="5"
    compact_edges()
    if os.getenv("W17_SMART_ORIG") in ("reuse","park"):
        env["RFF_BATCH_READ"]=os.environ["W17_SMART_ORIG"]
    if os.getenv("W17_SMART_ORIG")=="tail":
        env.update(RFF_BATCH_READ="park",RFF_ALIGN_PART="tail")
    if os.getenv("W17_SMART_ORIG")=="interior":
        env.update(RFF_BATCH_READ="park",RFF_ALIGN_PART="interior")
    if os.getenv("W17_SMART_ORIG")=="slots":
        env.update(RFF_BATCH_READ="park",RFF_COPY_FIRST="1")
    if os.getenv("W17_SMART_ORIG")=="aligned":
        env.update(RFF_BATCH_READ="park",RFF_ALIGN_PART="8")
    if os.getenv("W17_SMART_ORIG")=="9":
        env["RFF_BATCH_READ"]="parallel"
    if os.getenv("W17_SMART_ORIG")=="8":
        env["RFF_BATCH_READ"]="wide"
    if os.getenv("W17_SMART_ORIG")=="7":
        env["RFF_BATCH_READ"]="1"
    with ThreadingHTTPServer(("127.0.0.1",9093),Fault) as server:
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            for stage in ("copy","upload","complete","abort"):
                for failure in ("reject","lost","kill"):
                    exercise(server,stage,failure)
        finally:
            server.shutdown()
            thread.join()
