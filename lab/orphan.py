"""Explicit cleanup after offline export in the disposable W17 worker only."""
import hashlib
import re


def reconcile(client, bucket, key, record, exported, *, apply=False):
    """Caller has stopped the mount. Never resume, complete or delete an object."""
    if (not re.fullmatch(r"rff-[a-f0-9]{16}", bucket)
            or client.meta.endpoint_url.rstrip("/") not in
            ("http://127.0.0.1:9000", "http://127.0.0.1:9102")
            or record["endpoint"].rstrip("/") != "http://127.0.0.1:9080"
            or record["version"] != 2 or record["bucket"] != bucket or record["key"] != key
            or record.get("source") is not None or record.get("confirmed") is not None
            or record["sha256"] != hashlib.sha256(exported).hexdigest()):
        raise ValueError("journal or export mismatch")
    progress = record["multipart"]
    token = progress["upload_id"]
    if (progress["step"] not in ("parts","aborting")
            or not isinstance(token,str) or not token):
        raise ValueError("unsafe multipart state")

    def pending():
        page = client.list_multipart_uploads(Bucket=bucket, Prefix=key)
        if page.get("IsTruncated"):
            raise ValueError("incomplete inventory")
        return any(x["Key"] == key and x["UploadId"] == token for x in page.get("Uploads", []))

    if not pending():
        return "absent"
    if not apply:
        return "pending"
    try:
        result = client.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=token)
        if result["ResponseMetadata"]["HTTPStatusCode"] != 204:
            raise RuntimeError("abort not confirmed")
    except client.exceptions.ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchUpload":
            raise
    if pending():
        raise RuntimeError("upload still pending")
    return "cleared"


def from_export(client, bucket, key, stage, export, inode, *, apply=False):
    """Check a single stopped workspace against its private offline export."""
    from contextlib import ExitStack
    import fcntl
    import json
    import os
    import stat

    if type(inode) is not int or inode <= 0:
        raise ValueError("invalid inode")

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate journal field")
        return obj

    with ExitStack() as stack:
        def directory(path):
            fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError("private directory required")
            return fd, (info.st_dev, info.st_ino)

        def read(fd, suffix, limit):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(f"{inode}.{suffix}", flags, dir_fd=fd), "rb") as f:
                info = os.fstat(f.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > limit):
                    raise ValueError("invalid recovery file")
                data = f.read(limit+1)
                if len(data) != info.st_size:
                    raise ValueError("recovery file changed")
                return data

        root, source = directory(stage)
        fcntl.flock(root, fcntl.LOCK_EX | fcntl.LOCK_NB)
        out, dest = directory(export)
        if source == dest:
            raise ValueError("independent export required")
        def record(fd):
            return json.loads(read(fd,"json",65536), object_pairs_hook=unique)
        journal = record(root)
        if (journal != record(out) or journal.get("phase") not in ("sending","conflict")
                or not journal.get("base")):
            raise ValueError("journal state mismatch")
        exported = read(out,"data",64<<20)
        if read(root,"data",64<<20) != exported:
            raise ValueError("draft mismatch")
        return reconcile(client,bucket,key,journal,exported,apply=apply)


if __name__ == "__main__":
    import argparse
    import os
    if os.geteuid()==0 or not __debug__:
        raise SystemExit("requires an unprivileged isolated worker")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage")
    parser.add_argument("export")
    parser.add_argument("inode",type=int)
    parser.add_argument("key")
    parser.add_argument("--apply",action="store_true")
    options = parser.parse_args()
    from write_contract import bucket, client
    print(from_export(client,bucket,options.key,options.stage,options.export,options.inode,
                      apply=options.apply))
