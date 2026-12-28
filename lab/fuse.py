"""Exercise actual Linux kernel requests as an unprivileged mount owner."""

import concurrent.futures
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

assert os.getuid() != 0
for mode in [signal.SIGINT, signal.SIGTERM, None]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proc = subprocess.Popen([sys.argv[1], tmp], stdout=subprocess.PIPE, text=True)
        try:
            for _ in range(200):
                if os.path.ismount(tmp):
                    break
                assert proc.poll() is None
                time.sleep(0.02)
            assert os.path.ismount(tmp)
            with (
                (root / "data").open("rb", buffering=0) as f,
                concurrent.futures.ThreadPoolExecutor() as pool,
            ):
                future = pool.submit(os.pread, f.fileno(), 2**21, 0)
                assert select.select([proc.stdout], [], [], 3)[0]
                first = proc.stdout.readline()
                assert first.startswith("read 0 ")
                start = time.monotonic()
                assert (root / "other").stat().st_size == 2**22
                elapsed = time.monotonic() - start
                assert not future.done(), "stat blocked behind read"
                assert future.result(timeout=5) == bytes(range(256)) * 8192
                assert os.pread(f.fileno(), 10, 2**22 - 2) == bytes([254, 255])
            if mode:
                proc.send_signal(mode)
            else:
                subprocess.run(["fusermount3", "-u", tmp], check=True)
            assert proc.wait(timeout=5) == 0
            assert not os.path.ismount(tmp)
            requests = [
                line.split() for line in (first + proc.stdout.read()).splitlines()
            ]
            print(
                mode,
                "stat_ms",
                round(elapsed * 1000, 2),
                "max_read",
                max(int(row[2]) for row in requests),
            )
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if os.path.ismount(tmp):
                subprocess.run(["fusermount3", "-u", tmp], check=True)
