"""Linux integration checks with a real read-only RustFS mount."""
import os
import subprocess
import tempfile
import time
from pathlib import Path

assert os.getuid() != 0
env = dict(os.environ, AWS_ACCESS_KEY_ID=os.environ["READER"],
           AWS_SECRET_ACCESS_KEY=os.environ["READER_SECRET"])
with tempfile.TemporaryDirectory() as d:
    root = Path(d) / "mount"
    root.mkdir()
    proc = subprocess.Popen([
        "/fixtures/rustfs-fuse", "mount", os.environ["BUCKET"], str(root),
        "--endpoint", "http://127.0.0.1:9000", "--allow-http", "--directories-only"
    ], env=env)
    try:
        for _ in range(300):
            if os.path.ismount(root):
                break
            assert proc.poll() is None
            time.sleep(.05)
        assert os.path.ismount(root)
        assert sorted(os.listdir(root)) == ["edge", "empty", "small", "中文 空格+%2F"]
        assert not os.listdir(root / "empty")
        assert (root / "中文 空格+%2F").stat().st_size == 4
        assert sorted(os.listdir(root / "edge")) == ["a", "a-1"]
        assert (root / "edge/a").is_dir()
        assert (root / "edge/a/b").is_file()
        small = root / "small"
        expected = [f"{i:05}" for i in range(10001)]
        assert subprocess.check_output(["ls", "-1U", small], text=True).splitlines() == expected
        assert subprocess.check_output(["stat", "-c", "%s:%a", small / "10000"], text=True).strip() == "4096:444"
        assert sorted(subprocess.check_output(["find", small, "-type", "f", "-printf", "%f\\n"], text=True).splitlines()) == expected
        print("ls/stat/find: 10001 files and directory precedence OK")
        exe = Path(d) / "seek"
        subprocess.run(["cc", "-Wall", "-Werror", "/lab/seek.c", "-o", exe], check=True)
        subprocess.run([exe, small], check=True)
        proc.terminate()
        assert proc.wait(timeout=10) == 0
        assert not os.path.ismount(root)
        print("unmounted")
    finally:
        if os.path.ismount(root):
            subprocess.run(["fusermount3", "-u", root], check=True)
        if proc.poll() is None:
            proc.kill()
            proc.wait()
