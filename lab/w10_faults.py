"""Run only inside a new W10 worker. The host controls the four named volumes."""
from contextlib import suppress
import errno
import hashlib
import json
import signal
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from botocore.exceptions import BotoCoreError, ClientError

from lab_routes import port
from write_contract import observers, put, read, read_one, bucket
from recovery import session, export, attempt, state, server, shutdown

assert len(observers) == 4 and bucket.startswith("rff-") and __debug__


def control(step):
    print("CONTROL", step, flush=True)
    ack = Path("/tmp/ack-" + step)
    for _ in range(900):
        if ack.exists():
            ack.unlink()
            return
        time.sleep(.1)
    raise TimeoutError(step)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def log(case, rep, err, expected, exit_code=None, **detail):
    if exit_code is None:
        exit_code = state.exit_code
    row = dict(case=case, run=bucket, rep=rep, errno=err, exit=exit_code,
               attempted=state.attempted, forwarded=state.forwarded, committed=state.committed,
               remote_sha256=digest(expected), **detail)
    print(json.dumps(row, separators=(",", ":")), flush=True)


def recover(root, data):
    before = state.mutations
    assert export(root, False, name="offline")[1] == data
    status, content = export(root)
    assert content == data and state.mutations == before
    return dict(phase=status["phase"], target=status["target"], source=status.get("source"),
                export_sha256=digest(content), replay=0)


def reset():
    state.backend = port("MOUNT", "A")
    state.forwarded = state.committed = state.attempted = 0


def restored(key, expected, start):
    first = None
    while time.monotonic() - start < 300:
        ready = 0
        for node in observers:
            try:
                actual = read_one(node, key)
            except (BotoCoreError, ClientError):
                continue
            assert actual == expected, "unexpected bytes during rejoin"
            if first is None:
                first = time.monotonic() - start
            ready += 1
        elapsed = time.monotonic() - start
        if ready == 4 and elapsed <= 300:
            return dict(first_s=round(first, 3), all_s=round(elapsed, 3))
        time.sleep(.5)
    raise TimeoutError("rejoin")


def outage(root, rep, live):
    key = f"nodes-{live}-{rep}"
    old, data = (key + "-original").encode(), (key + "-pending").encode()
    assert put(key, old) == 200 and read(key) == old
    reset()
    state.backend = port("MOUNT", "D")
    ok = live == 3
    with session(root, clean=ok) as m:
        fd = os.open(m / key, os.O_RDWR | os.O_TRUNC)
        assert os.write(fd, data) == len(data)
        control(f"down{live}")
        state.backend = port("MOUNT", "A")
        probe = "permission-" + key
        try:
            observers[0].put_object(Bucket=bucket, Key=probe, Body=data)
            status = 200
            error_code = None
        except ClientError as exc:
            error_code = exc.response["Error"]["Code"]
            status = exc.response["ResponseMetadata"]["HTTPStatusCode"]
        print("Witness", live, status, flush=True)
        assert status == (200 if ok else 503)
        if ok:
            os.fsync(fd)
            err = 0
            os.close(fd)
            assert state.committed == 1
            assert all(read_one(n, key) == data for n in observers[:live])
        else:
            err = attempt(lambda: os.fsync(fd))
            attempt(lambda: os.close(fd))
            assert state.committed == 0
        start = time.monotonic()
        control(f"up{live}")
        expected = data if ok else old
        timing = restored(key, expected, start)
        assert read(probe) == (data if ok else None)
    info = {} if ok else recover(root, data)
    assert read(key) == expected
    log("outage", rep, err, expected, live=live, witness=status, error_code=error_code, **timing, **info)


def interrupted(root, rep, case):
    reset()
    old, edited = b"original", f"draft-{rep}".encode()
    assert put("doc", old) == 200 and read("doc") == old
    expected = old
    err = 0
    with session(root) as m:
        fd = os.open(m / "doc", os.O_WRONLY | os.O_TRUNC)
        assert os.write(fd, edited) == len(edited)
        if case == "full":
            fill = root / "fill"
            with fill.open("wb", buffering=0) as f:
                with suppress(OSError):
                    for _ in range(64):
                        f.write(bytes(65536))
            assert os.statvfs(root).f_bavail == 0
            err = attempt(lambda: os.pwrite(fd, b"x", 1 << 20), errno.ENOSPC)
            attempt(lambda: os.close(fd), errno.ENOSPC)
            fill.unlink()
        elif case == "revoke":
            control("revoke")
            err = attempt(lambda: os.fsync(fd), errno.EACCES)
            attempt(lambda: os.close(fd), errno.EACCES)
            control("grant")
        elif case == "crash":
            os.fsync(fd)
            expected = edited
            server.proc.kill()
            assert server.proc.wait(timeout=10) == -9
            with suppress(OSError):
                os.close(fd)
        else:
            state.fault = (case, "PUT")
            err = attempt(lambda: os.fsync(fd))
            attempt(lambda: os.close(fd))
            if case == "lost":
                expected = edited
    timing = restored("doc", expected, time.monotonic())
    assert state.committed == int(case in ("crash", "lost"))
    if case == "crash":
        killed = state.exit_code
        assert killed == -signal.SIGKILL
        with session(root / "restart", clean=True) as m:
            assert (m / "doc").read_bytes() == edited
        detail = dict(exit_code=killed, remount_exit=state.exit_code)
    else:
        detail = recover(root, edited)
        assert detail["target"] == ("bytes_match" if case == "lost" else "base_present")
        if case in ("lost", "disconnect"):
            assert state.attempted == 1 and state.forwarded == int(case == "lost")
    log(case, rep, err, expected, **timing, **detail)


def rename(root, rep, event):
    reset()
    original = f"saved-{rep}".encode()
    backup = f"backup-{event}-{rep}"
    assert put("doc", original) == 200 and put(backup, b"previous") == 200
    with session(root) as m:
        state.fault = (event, "DELETE")
        err = attempt(lambda: (m / "doc").replace(m / backup))
    timing = restored(backup, original, time.monotonic())
    detail = recover(root, original)
    assert detail["phase"] == "cleanup" and detail["target"] == "confirmed_match"
    assert detail["source"] == ("different" if event == "race" else "base_present")
    assert read("doc") == (b"external" if event == "race" else original)
    assert state.committed == 1
    log("rename-" + event, rep, err, original, **timing, **detail)


def file_faults():
    for rep in range(3):
        for case in ("disconnect", "lost", "full", "revoke", "crash"):
            with TemporaryDirectory(dir="/scratch" if case == "full" else None) as tmp:
                interrupted(Path(tmp), rep, case)
        for event in ("before", "race"):
            with TemporaryDirectory() as tmp:
                rename(Path(tmp), rep, event)


try:
    file_faults()
    for rep in range(3):
        for live in (3, 2):
            with TemporaryDirectory() as tmp:
                outage(Path(tmp), rep, live)
            for previous in range(rep + 1):
                key = f"nodes-3-{previous}"
                assert read(key) == (key + "-pending").encode()
                if previous < rep or live == 2:
                    key = f"nodes-2-{previous}"
                    assert read(key) == (key + "-original").encode()
    print("PASS all prior outage keys rechecked after every rejoin")
finally:
    shutdown()
