"""Recheck the package and both rounds from downloaded Actions artifacts."""
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys
import tarfile

from version import VERSION

if not __debug__:
    raise SystemExit("Requires assertions")
root = Path(sys.argv[1])
commit, digest = sys.argv[2:]
assert re.fullmatch("[a-f0-9]{40}", commit)
base = f"rustfs-fuse-v{VERSION}-linux-x86_64"
archive = root / "package" / (base + ".tar.gz")
assert sha256(archive.read_bytes()).hexdigest() == digest
assert (archive.parent / "SHA256SUMS").read_text() == f"{digest}  {archive.name}\n"
with tarfile.open(archive) as package:
    info = package.extractfile(base + "/BUILDINFO").read()
    assert info.startswith(f"version={VERSION}\ncommit={commit}\ntarget=x86_64-unknown-linux-gnu\n".encode())
    header = package.extractfile(base + "/rustfs-fuse").read(20)
    assert header[:6] == b"\x7fELF\x02\x01" and header[18:] == b"\x3e\x00"

checks = {
    "writes": [("summarize_w08", "races.jsonl"), ("check_w09", ".")],
    "faults": [("summarize_w08", "gate.jsonl"), ("check_w10_faults", "faults.jsonl")],
    "bench": [("summarize_w10", "bench.jsonl")],
    "regression": [("check_regression", "N1.log")],
}
runs, attempts = set(), set()
for lane, scripts in checks.items():
    folder = root / lane
    assert "runner=github-hosted arch=X64" in (folder / "host.txt").read_text()
    assert {p.name for p in folder.iterdir() if p.is_dir()} == {"1", "2"}
    for number in ("1", "2"):
        d = folder / number
        assert (d / "BUILDINFO").read_bytes() == info
        run, attempt, name, n, sha, pin, duration = (d / "pass.txt").read_text().split()
        attempts.add((int(run), int(attempt)))
        assert (name, n, sha, pin) == (lane, number, commit, digest) and int(duration) > 0
        results = d / "results"
        for script, path in scripts:
            subprocess.run([sys.executable, Path(__file__).with_name(script + ".py"),
                            results / path], check=True)
        logs = list(results.glob("*.log"))
        assert len(logs) == {"writes": 4, "faults": 2, "bench": 3, "regression": 1}[lane]
        for log in logs:
            lines = log.read_text().splitlines()
            first, = [s for s in lines if s.startswith("lab=")]
            ident = first.split()[1]
            assert ident.startswith("rff-") and ident not in runs
            runs.add(ident)
            assert lines.count("PASS cleanup " + ident) == 1
            if log.stem not in ("gate", "contract"):
                assert lines.count(base + ".tar.gz: OK") == 1
                assert "rustfs-fuse " + VERSION in lines
                assert "PASS " + log.stem.replace("faults", "A") + " complete, no remaining mounts" in lines
assert len(attempts) == 1 and len(runs) == 20
print("PASS W11", attempts.pop(), commit, digest, len(runs), "isolated runs")
