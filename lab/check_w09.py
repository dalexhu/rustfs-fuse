"""Validate the three unprivileged FUSE runs, including distinct run IDs."""
from pathlib import Path
import sys

if not __debug__:
    raise SystemExit("Requires assertions")
runs = set()
reference = None
for route in ["N1", "A", "proxy"]:
    path = Path(sys.argv[1]) / (route + ".log")
    lines = path.read_text().splitlines()
    header, = [line for line in lines if line.startswith("W09 ")]
    _, name, run = header.split()
    assert name == route and run.startswith("rff-") and run not in runs
    runs.add(run)
    results = [s[5:] for s in lines if s.startswith("PASS ")]
    total = len(results)
    assert len(set(results)) == total
    assert results.pop() == "cleanup " + run
    assert results.pop() == route + " complete, no remaining mounts"
    if route != "N1":
        prefix = "successful PUT backends "
        entry = results.pop()
        assert entry.startswith(prefix)
        assert int(entry[len(prefix):]) in ([1] if route == "A" else [2, 3, 4])
    port = 9000 if route == "N1" else 9104
    results.remove(f"independent remount http://127.0.0.1:{port}")
    assert len(results) == 32
    if reference is None:
        reference = results
    assert reference == results, route
    print(f"Verified {route} {run}: {total} PASS lines")
