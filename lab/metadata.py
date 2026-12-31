"""P01–P03. Separate writer and mount containers, sharing only RustFS."""
import errno
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
from pathlib import Path

bucket = os.environ["BUCKET"]


def mutate(action):
    import boto3

    s3 = boto3.client("s3", endpoint_url="http://127.0.0.1:9000",
                      region_name="us-east-1",
                      aws_access_key_id=os.environ["RUSTFS_ACCESS_KEY"],
                      aws_secret_access_key=os.environ["RUSTFS_SECRET_KEY"])
    if action == "replace":
        s3.put_object(Bucket=bucket, Key="small/00000", Body=b"replacement")
    elif action == "delete":
        s3.delete_object(Bucket=bucket, Key="small/00000")
    elif action == "conflict":
        # Restore the page boundary, then put the child on the following page.
        s3.put_object(Bucket=bucket, Key="small/00000", Body=b"restored")
        s3.put_object(Bucket=bucket, Key="small/00999/x", Body=b"child")
        args = dict(Bucket=bucket, Prefix="small/", Delimiter="/", MaxKeys=1000)
        first = s3.list_objects_v2(**args)
        assert first["Contents"][-1]["Key"] == "small/00999"
        second = s3.list_objects_v2(**args, ContinuationToken=first["NextContinuationToken"])
        assert second["CommonPrefixes"][0]["Prefix"] == "small/00999/"
    else:
        raise ValueError(action)


def phase(action):
    Path("/tmp/request-" + action).touch()
    for _ in range(400):
        if Path("/tmp/done-" + action).exists():
            return
        time.sleep(.05)
    raise TimeoutError(action)


def expect(code, operation):
    try:
        operation()
    except OSError as exc:
        assert exc.errno == code, (exc.errno, code)
    else:
        raise AssertionError(f"expected {code}")


def baseline(folder, trace, events, ttl):
    def measure(label, count, operation):
        result = operation()
        # Each phase is synchronous. Allow nginx to finish logging the last reply.
        time.sleep(.1)
        calls = Counter(line.split()[1] for line in trace if line.startswith("lab "))
        wire = Counter()
        for line in events:
            method, status, conditional, ranged = line.split()
            assert method in ("LIST", "HEAD", "GET")
            assert status in ("200", "206")
            if method == "GET":
                assert (status, conditional, ranged) == ("206", "1", "1")
            wire[method] += 1
        store = {op: calls.pop(op, 0) for op in ("LIST", "HEAD", "GET")}
        assert store == {op: wire[op] for op in store}, (label, store, wire)
        required = {"list": "readdir", "stat": "lookup_child", "open": "open",
                    "fstat": "getattr_file", "pread": "read"}
        assert calls[required[label]] >= count, (label, calls)
        if ttl and label == "stat":
            assert calls["list_attr_hit"] == count, calls
            assert store == {"HEAD": 2 * count, "LIST": 2 * count, "GET": 0}
        if label == "pread":
            assert store["GET"] == 1
        print(json.dumps(dict(phase=label, count=count, fuse=calls, store=store,
                              proxy=dict(wire)), sort_keys=True))
        return result

    names = measure("list", 1, lambda: sorted(os.listdir(folder)))
    assert names == [f"{i:05}" for i in range(10001)]
    paths = [folder / name for name in names[:32]]
    sizes = measure("stat", len(paths), lambda: [p.stat().st_size for p in paths])
    assert sizes == [4096] * len(paths)
    fd = measure("open", 1, lambda: os.open(folder / names[-1], os.O_RDONLY))
    try:
        assert measure("fstat", 1, lambda: os.fstat(fd)).st_size == 4096
        assert len(measure("pread", 1, lambda: os.pread(fd, 32, 0))) == 32
    finally:
        os.close(fd)


def regression(folder, ttl):
    path = folder / "00000"
    with path.open("rb", buffering=0) as old:
        assert len(old.read(8)) == 8
        phase("replace")
        expect(errno.ESTALE, lambda: os.pread(old.fileno(), 8, 0))
        assert path.stat().st_size == len(b"replacement")
        with path.open("rb", buffering=0) as fresh:
            assert fresh.read() == b"replacement"
            if ttl:
                assert len(os.listdir(folder)) == 10001
            phase("delete")
            if ttl:
                expect(errno.ENOENT, lambda: os.close(os.open(path, os.O_PATH)))
                print("PASS deleted O_PATH ENOENT")
            expect(errno.ESTALE, lambda: os.pread(fresh.fileno(), 8, 0))
            expect(errno.ENOENT, path.stat)
            expect(errno.ENOENT, path.read_bytes)
        print("PASS replace, reopen, delete, stale handles")

    conflict = folder / "00999"
    with conflict.open("rb", buffering=0) as old:
        original = os.pread(old.fileno(), 8, 0)
        phase("conflict")
        assert path.read_bytes() == b"restored"
        assert sorted(os.listdir(folder)) == [f"{i:05}" for i in range(10001)]
        assert conflict.is_dir() and (conflict / "x").read_bytes() == b"child"
        assert os.pread(old.fileno(), 8, 0) == original
        print("PASS paginated conflict, directory wins, original handle intact")

    with path.open("rb", buffering=0) as handle:
        assert os.pread(handle.fileno(), 8, 0) == b"restored"
        phase("revoke")
        assert len(os.listdir(folder)) == 10001
        if ttl:
            expect(errno.EACCES, lambda: os.close(os.open(path, os.O_PATH)))
            print("PASS revoked O_PATH EACCES")
        expect(errno.EACCES, path.stat)
        expect(errno.EACCES, lambda: os.close(os.open(path, os.O_RDONLY)))
        expect(errno.EACCES, lambda: os.pread(handle.fileno(), 8, 0))
        phase("restore")
        assert path.read_bytes() == b"restored"
        print("PASS list allowed, stat/open/read denied, reopen after restore")


def contention(folder, trace, events, enabled):
    """Compare synchronous bursts. Count operations, not timing under tracing."""
    for mode, readers in [("serial", 1), ("same", 8), ("distinct", 8)]:
        paths = [folder / f"{i if mode == 'distinct' else 0:05}" for i in range(readers)]
        with ExitStack() as stack, ThreadPoolExecutor(readers) as pool:
            fds = [stack.enter_context(p.open("rb", buffering=0)).fileno() for p in paths]
            time.sleep(.1)
            trace.seek(0, 2)
            events.seek(0, 2)
            for op in ("fstat", "stat"):
                gate = Barrier(readers, timeout=5)

                def burst(index):
                    gate.wait()
                    if op == "fstat":
                        return os.fstat(fds[index]).st_size
                    return paths[index].stat().st_size

                rounds = 32
                for _ in range(rounds):
                    assert list(pool.map(burst, range(readers))) == [4096] * readers
                time.sleep(.1)
                calls = Counter(line.split()[1] for line in trace if line.startswith("lab "))
                wire = Counter()
                for line in events:
                    method, status, _, _ = line.split()
                    assert method in ("HEAD", "LIST") and status == "200"
                    wire[method] += 1
                count = rounds * readers
                assert calls["getattr_file"] == count
                assert all(calls[m] == wire[m] for m in ("HEAD", "LIST"))
                # One logical query per lookup, another HEAD for each file
                # lookup, and one HEAD for each file getattr.
                logical = calls["lookup_root"] + 2 * calls["lookup_child"] + count
                assert sum(wire.values()) + calls["joined"] == logical
                if not enabled or readers == 1 or (mode == "distinct" and op == "fstat"):
                    assert calls["joined"] == 0
                print(json.dumps(dict(enabled=enabled, mode=mode, op=op, calls=count,
                                      logical=logical, joined=calls["joined"],
                                      head=wire["HEAD"], listing=wire["LIST"]), sort_keys=True))


def run(enabled=False, compare=False, ttl=0):
    assert os.getuid() != 0
    env = dict(os.environ, AWS_ACCESS_KEY_ID=os.environ["READER"],
               AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"], RUSTFS_FUSE_LAB_TRACE="1")
    env["RUSTFS_FUSE_LAB_LIST_TTL_MS"] = str(ttl)
    env["RUSTFS_FUSE_LAB_COALESCE"] = "1" if enabled else "0"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "mount"
        root.mkdir()
        log = Path(tmp) / "trace"
        with log.open("w") as output:
            proc = subprocess.Popen([
                "/fixtures/rustfs-fuse", "mount", bucket, str(root), "--endpoint",
                "http://127.0.0.1:9080", "--allow-http", "--read-only"
            ], env=env, stderr=output)
        try:
            for _ in range(300):
                if os.path.ismount(root):
                    break
                assert proc.poll() is None
                time.sleep(.05)
            assert os.path.ismount(root)
            with log.open() as trace, open("/counts/events") as events:
                time.sleep(.1)
                # Exclude startup preflight.
                trace.seek(0, 2)
                events.seek(0, 2)
                baseline(root / "small", trace, events, ttl)
                if ttl:
                    time.sleep(ttl / 1000 + .1)
                    assert (root / "small/00000").stat().st_size == 4096
                    time.sleep(.1)
                    calls = Counter(line.split()[1] for line in trace if line.startswith("lab "))
                    assert not calls["list_attr_hit"] and calls["HEAD"] == 2, calls
                    assert len(os.listdir(root / "small")) == 10001
                    print("PASS TTL expired and refreshed")
                if compare:
                    contention(root / "small", trace, events, enabled)
                    if not enabled:
                        return
                regression(root / "small", ttl)
                time.sleep(.1)
                statuses = Counter()
                for line in events:
                    method, status, conditional, ranged = line.split()
                    assert method in ("LIST", "HEAD", "GET")
                    if method == "GET":
                        assert (conditional, ranged) == ("1", "1")
                    statuses[method, status] += 1
                for pair in [("GET", "412"), ("GET", "404"), ("HEAD", "403"), ("GET", "403")]:
                    assert statuses[pair] > 0, (pair, statuses)
                print("PASS proxy observed 412, 404, HEAD/GET 403 and no writes")
        finally:
            if os.path.ismount(root):
                subprocess.run(["fusermount3", "-u", root], check=True)
            assert proc.wait(timeout=10) == 0
            assert not os.path.ismount(root)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        mutate(sys.argv[1])
    elif os.environ.get("RFF_EXPERIMENT") == "reuse":
        run(ttl=3000)
    elif os.environ.get("RFF_EXPERIMENT") == "coalesce":
        run(compare=True)
        run(enabled=True, compare=True)
    else:
        run()
