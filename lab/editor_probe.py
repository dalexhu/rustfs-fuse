"""Local staging experiment against the disposable S3 lab. No FUSE callbacks."""
import hashlib
import json
import os
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory


def probe(client, bucket, put, read, version):
    assert os.getuid() != 0
    key = "editor.txt"
    original = b"document\n" * 4096
    assert put(key, original, IfNoneMatch="*") == 200
    base = version(key)
    with TemporaryDirectory() as root:
        path = Path(root) / "document"
        reply = client.get_object(Bucket=bucket, Key=key, IfMatch=base)
        path.write_bytes(reply["Body"].read())
        expected = bytearray(original)
        rng = Random(42)
        with path.open("r+b", buffering=0) as handle:
            for i in range(128):
                offset = rng.randrange(len(original) - 64)
                data = bytes([i]) * 64
                assert os.pwrite(handle.fileno(), data, offset) == len(data)
                expected[offset:offset+64] = data
            handle.truncate(8192)
            assert os.pwrite(handle.fileno(), b"end", 9000) == 3
            os.fsync(handle.fileno())
        expected = bytes(expected[:8192]) + bytes(808) + b"end"
        assert path.read_bytes() == expected and read(key) == original
        assert put(key, path.read_bytes(), IfMatch=base) == 200
        assert read(key) == expected
        print(json.dumps(dict(op="pwrite", edits=128, truncate=8192, hole=808,
                              sha256=hashlib.sha256(expected).hexdigest())))
        for external in (False, True):
            base = version(key)
            temp = path.with_suffix(".tmp")
            edited = b"second edit\n" if external else b"first edit\n"
            with temp.open("xb") as handle:
                handle.write(edited)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
            if external:
                assert put(key, b"external") == 200
            code = put(key, path.read_bytes(), IfMatch=base)
            assert code == (412 if external else 200)
            assert read(key) == (b"external" if external else edited)
            assert path.read_bytes() == edited
            print(json.dumps(dict(op="local replace", external=external, status=code,
                                  remote_verified=True, local_verified=True)))
