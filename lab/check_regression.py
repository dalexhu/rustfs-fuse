"""Check one packaged run of the write regressions from its complete log."""
from pathlib import Path
import re
import sys

if not __debug__:
    raise SystemExit("Requires assertions")
lines = Path(sys.argv[1]).read_text().splitlines()
header, = [s for s in lines if s.startswith("regression ")]
assert re.fullmatch(r"regression N1 rff-[a-f0-9]{16}", header)
run = header.split()[2]
assert [s for s in lines if s.startswith("scan deleted ")] == ["scan deleted 600 remaining 0"]
seconds, = [float(s.split()[-1]) for s in lines if s.startswith("slow PUT seconds ")]
# Alpha.2 gave up after 10 s. The current limit for 64 MiB is 74 s.
assert 10 < seconds < 74
assert [s for s in lines if s.startswith("PASS ")] == [
    "PASS namespace conflict identifies key",
    "PASS streaming delete and slow conditional PUT",
    "PASS N1 complete, no remaining mounts",
    "PASS cleanup " + run]
print(f"Verified regressions {run}: 600 deleted, slow PUT {seconds:.1f} s")
