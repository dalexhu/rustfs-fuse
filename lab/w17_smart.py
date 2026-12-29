"""Interleave three persistent mounts, one writer per key, in the W09 lab."""
from contextlib import ExitStack
from itertools import permutations
import json
import os
from tempfile import TemporaryFile
from time import monotonic_ns, sleep
from w17_client import (PART, bucket, check_pending, collect, env, events, put,
                        read, session, status, client)


def compact_mode():
    if os.getenv("W17_SMART") == "5":
        return "w17-dsync"
    if os.getenv("W17_SMART") == "4":
        return "w17-wave"
    return "w17-minimal" if os.getenv("W17_SMART") == "3" else "w17-compact"


def safety(compact=False):
    """Exercise a failed copy on both smart and compact paths."""
    import errno
    from http.server import HTTPServer
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from threading import Thread
    import rust_editor
    from w16 import export
    from w17_client import Lost

    rust_editor.env["RUSTFS_FUSE_LAB_COPY"] = compact_mode() if compact else "w17-smart"
    with HTTPServer(("127.0.0.1", 9091), Lost) as server:
        server.calls = 0
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for key, code in (("conflict", errno.ESTALE), ("lost", errno.EIO)):
                original = bytes(4*PART)
                if compact:
                    original = b"A"+original[1:]
                assert put(key, original) == 200
                with TemporaryDirectory() as tmp:
                    mount, stage = Path(tmp)/"mnt", Path(tmp)/"stage"
                    mount.mkdir()
                    with rust_editor.session(mount, stage, dirty=True, observer=9080, quota=64):
                        fd = os.open(mount/key, os.O_RDWR)
                        if compact:
                            os.lseek(fd, 1, os.SEEK_SET)
                        else:
                            assert os.write(fd, b"A") == 1
                            os.fsync(fd)
                        assert os.write(fd, b"B") == 1
                        rust_editor.fails(code, lambda: os.fsync(fd))
                        rust_editor.fails(code, lambda: os.close(fd))
                    journal, = stage.glob("*.json")
                    expected = "aborted" if key == "conflict" else "completing"
                    assert json.loads(journal.read_bytes())["multipart"]["step"] == expected
                    draft = b"AB"+original[2:]
                    export(stage, draft)
                    assert read(key) == (draft if key == "lost" else b"A"+original[1:])
                    check_pending()
                    print("PASS compact" if compact else "PASS smart", key)
            assert server.calls == 1 and server.code == 200
        finally:
            server.shutdown()
            thread.join()


def coverage():
    """PUT-only edits must not contaminate the sparse-edit calibration."""
    env.update(RUSTFS_FUSE_LAB_COPY="w17-smart", RFF_SMART_TRACE="1")
    for count in (3, 4):
        key = f"size{count}"
        model = bytearray(count*PART)
        assert put(key, bytes(model)) == 200
        with TemporaryFile() as trace:
            with session(stderr=trace) as (mnt, _, _):
                with (mnt/key).open("r+b", buffering=0) as f:
                    for i, offset in enumerate((10, PART-1, 20, PART+5)):
                        events.seek(0, 2)
                        if i == 3:
                            f.truncate(len(model)-1)
                            model.pop()
                        assert os.pwrite(f.fileno(), b"AB", offset) == 2
                        model[offset:offset+2] = b"AB"
                        os.fsync(f.fileno())
                        os.fsync(f.fileno())
                        stats = collect()
                        expected = PART if count == 4 and i == 2 else len(model)
                        assert stats["upload"] == expected and stats["copied"] == len(model)-expected
                        assert read(key) == model
                        check_pending()
            trace.seek(0)
            choices = [line.split()[1] for line in trace if line.startswith(b"smart ")]
            assert choices == ([b"false", b"true"] if count == 4 else [])
        assert status(client.delete_object, Key=key) == 204
    print("PASS smart size, coverage, resize and clean sync")


def compact_edges():
    """Test writes outside the aligned benchmark, including the last short part."""
    env["RUSTFS_FUSE_LAB_COPY"] = compact_mode()
    key = "edges"
    model = bytearray(4*PART+123)
    assert put(key, bytes(model)) == 200
    with session() as (mnt, _, _):
        with (mnt/key).open("r+b", buffering=0) as f:
            # The last two cases must use the original 8 MiB mask.
            cases = [([PART-1], 5<<20), ([4*PART+122], 123),
                     ([PART+1, PART+4000], 5<<20), ([0, PART-2], PART),
                     ([2*PART-1, 2*PART], 2*PART)]
            for index, (offsets, upload) in enumerate(cases):
                events.seek(0, 2)
                for offset in offsets:
                    model[offset] = index+1
                    assert os.pwrite(f.fileno(), bytes([index+1]), offset) == 1
                os.fsync(f.fileno())
                os.fsync(f.fileno())
                traffic = collect()
                assert traffic["upload"] == upload and traffic["copied"] == len(model)-upload, traffic
                assert read(key) == model
                check_pending()
            events.seek(0, 2)
            f.truncate(3*PART)
            os.fsync(f.fileno())
            traffic = collect()
            assert traffic["upload"] == 3*PART and not traffic["copied"]
            assert read(key) == model[:3*PART]
            check_pending()
    assert status(client.delete_object, Key=key) == 204
    print("PASS compact shifted, tail, disjoint, boundary, resize and clean sync")


def bench(compact=False):
    number = int(os.environ["W17_ROUND"])
    variants = ("put", "parallel", "compact" if compact else "smart")
    if os.getenv("W17_SMART") == "3":
        variants = ("put","compact","minimal")
    if os.getenv("W17_SMART") == "4":
        variants = ("put", "minimal", "wave")
    if os.getenv("W17_SMART") == "5":
        variants = ("put","wave","dsync")
        env["RFF_EDIT_TRACE"] = "1"
    traces = {}
    handles = {}
    model = bytearray(8*PART)
    with ExitStack() as stack:
        for key in variants:
            assert put(key, bytes(model)) == 200
            env.update(RUSTFS_FUSE_LAB_COPY="w17-"+key, RFF_SMART_TRACE="1")
            traces[key] = stack.enter_context(TemporaryFile())
            mount, _, _ = stack.enter_context(session(stderr=traces[key]))
            handles[key] = stack.enter_context((mount/key).open("r+b", buffering=0)).fileno()
        sleep(.1)
        cursor = 0
        for rep in range(36 if os.environ["W17_MODE"] == "full" else 8):
            offset = rep%8*PART + 42 + rep*7919
            model[offset] = 120
            for key in list(permutations(variants))[(rep+3*number)%6]:
                events.seek(0, 2)
                fd = handles[key]
                pos = os.fstat(traces[key].fileno()).st_size
                start = monotonic_ns()
                assert os.pwrite(fd, b"x", offset) == 1
                sync = monotonic_ns()
                os.fsync(fd)
                end = monotonic_ns()
                traffic = collect()
                if "dsync" in variants and key != "put":
                    lines = os.pread(traces[key].fileno(), 65536, pos)
                    event, = [s for s in lines.splitlines() if s.startswith(b"editing_ns ")]
                    _, write, install = event.split()
                    traffic.update(edit_ns=int(write),install_ns=int(install))
                copied = traffic["copied"]
                assert traffic["download"] == 0 and copied in (0, 7*PART, 59<<20), traffic
                assert traffic["upload"] == len(model)-copied
                if key in ("compact","minimal","wave","dsync"):
                    assert copied == 59<<20, traffic
                elif key == "smart":
                    trace = traces[key]
                    lines = os.pread(trace.fileno(), 65536, cursor)
                    cursor += len(lines)
                    event, = [s for s in lines.splitlines() if s.startswith(b"smart ")]
                    _, choice, ns = event.split()
                    assert choice == (b"true" if copied else b"false")
                    traffic["decision_ns"] = int(ns)
                else:
                    assert bool(copied) == (key == "parallel")
                assert read(key) == model
                check_pending()
                print(json.dumps(dict(run=bucket, route=os.environ["BENCH_ROUTE"], round=number,
                                      rep=rep, variant=key, offset=offset, ns=end-start,
                                      sync_ns=end-sync, **traffic)))
    for key in variants:
        assert status(client.delete_object, Key=key) == 204
    print("PASS persistent", variants[-1])


if __name__ == "__main__":
    compact = os.getenv("W17_SMART") in ("2","3","4","5")
    if os.environ["W17_MODE"] == "smoke":
        safety(compact)
        if compact:
            compact_edges()
        else:
            coverage()
    bench(compact)
