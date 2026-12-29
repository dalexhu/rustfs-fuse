"""Verify abort scope without credentials or a server."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from orphan import from_export


class Gone(Exception):
    response = {"Error":{"Code":"NoSuchUpload"}}


class Inventory:
    meta = SimpleNamespace(endpoint_url="http://127.0.0.1:9000")
    exceptions = SimpleNamespace(ClientError=Gone)
    race = truncated = stuck = False

    def __init__(self):
        self.live = {("doc","same"),("doc","other"),("document","same")}
        self.aborts = []

    def list_multipart_uploads(self, **kw):
        return dict(IsTruncated=self.truncated, Uploads=[dict(Key=k,UploadId=i) for k,i in self.live])

    def abort_multipart_upload(self, Key, UploadId, **kw):
        self.aborts.append((Key,UploadId))
        if not self.stuck:
            self.live.remove((Key,UploadId))
        if self.race:
            raise Gone()
        return {"ResponseMetadata":{"HTTPStatusCode":204}}


class Cleanup(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root,self.out = [Path(tmp.name)/n for n in ("stage","out")]
        self.client = Inventory()
        self.bucket = "rff-0123456789abcdef"
        self.record = dict(endpoint="http://127.0.0.1:9080/",bucket=self.bucket,key="doc",
                           phase="sending",version=2,base='"old"',source=None,confirmed=None,
                           sha256=hashlib.sha256(b"draft").hexdigest(),
                           multipart=dict(upload_id="same",step="parts"))
        for d in (self.root,self.out):
            d.mkdir(mode=0o700)
            for ext in ("json","data"):
                p=d/("1."+ext)
                p.touch(mode=0o600)
                p.write_bytes(b"draft" if ext=="data" else json.dumps(self.record).encode())

    def invoke(self, apply=True):
        return from_export(self.client,self.bucket,"doc",self.root,self.out,1,apply=apply)

    def test_scope(self):
        self.assertEqual(self.invoke(False),"pending")
        self.assertFalse(self.client.aborts)
        self.assertEqual(self.invoke(),"cleared")
        self.assertEqual(self.invoke(),"absent")
        self.assertEqual(self.client.aborts,[("doc","same")])
        self.assertEqual(self.client.live,{("doc","other"),("document","same")})

    def test_gone(self):
        self.client.race=True
        self.assertEqual(self.invoke(),"cleared")

    def test_still_present(self):
        self.client.stuck=True
        with self.assertRaises(RuntimeError):
            self.invoke()

    def test_truncated(self):
        self.client.truncated=True
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse(self.client.aborts)

    def test_refuse(self):
        for changes in [dict(endpoint="http://example.invalid"),dict(key="else"),
                        dict(bucket="other"),dict(confirmed='"etag"'),dict(sha256="invalid"),
                        dict(phase="confirmed"),dict(multipart=dict(step="completing",upload_id="same"))]:
            with self.subTest(changes=changes):
                for d in (self.root,self.out):
                    (d/"1.json").write_text(json.dumps(dict(self.record,**changes)))
                with self.assertRaises(ValueError):
                    self.invoke()
        self.assertFalse(self.client.aborts)

    def test_busy(self):
        fd=os.open(self.root,os.O_RDONLY)
        self.addCleanup(os.close,fd)
        fcntl.flock(fd,fcntl.LOCK_EX)
        with self.assertRaises(BlockingIOError):
            self.invoke()
        self.assertFalse(self.client.aborts)

    def test_damaged_export(self):
        (self.out/"1.data").write_bytes(b"damage")
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse(self.client.aborts)

    def test_link(self):
        p=self.out/"1.data"
        p.unlink()
        p.symlink_to(self.root/"1.data")
        with self.assertRaises(OSError):
            self.invoke()
        self.assertFalse(self.client.aborts)


if __name__=="__main__":
    unittest.main()
