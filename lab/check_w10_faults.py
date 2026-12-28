"""Check complete fault coverage, actual commits and retrieved bytes."""
import json
from hashlib import sha256
from pathlib import Path
import sys

if not __debug__:
    raise SystemExit("Requires assertions")
cases = ["disconnect", "lost", "full", "revoke", "crash", "rename-before", "rename-race", "outage3", "outage2"]
pending = {(case, rep) for case in cases for rep in range(3)}
rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
assert len({r["run"] for r in rows}) == 1
for r in rows:
    name, rep = r["case"] + str(r.get("live", "")), r["rep"]
    pending.remove((name, rep))
    assert 0 <= r["first_s"] <= r["all_s"] <= 300
    original = b"original"
    draft = f"draft-{rep}".encode()
    if name.startswith("outage"):
        key = f'nodes-{r["live"]}-{rep}'
        original, draft = (key+"-original").encode(), (key+"-pending").encode()
        assert r["witness"] == (200 if name == "outage3" else 503)
    if name.startswith("rename"):
        draft = f"saved-{rep}".encode()
        assert r["source"] == ("different" if name == "rename-race" else "base_present")
    committed = name in ("lost", "crash", "rename-before", "rename-race", "outage3")
    expected = draft if committed else original
    assert r["committed"] == int(committed)
    assert r["remote_sha256"] == sha256(expected).hexdigest()
    assert 0 <= r["committed"] <= r["forwarded"] <= r["attempted"] <= 1
    if name == "disconnect":
        assert r["attempted"] == 1 and r["forwarded"] == 0
    assert (r["errno"] == 0) == (name in ("crash", "outage3"))
    assert (r["exit"] == 0) == (name == "outage3")
    if name == "crash":
        assert r["exit"] == -9 and r["remount_exit"] == 0
    elif name != "outage3":
        assert r["replay"] == 0 and r["export_sha256"] == sha256(draft).hexdigest()
        target = "confirmed_match" if name.startswith("rename") else "bytes_match" if committed else "base_present"
        assert r["target"] == target
assert not pending, pending
print("| Case / 场景 | Runs | PUT attempted | Forwarded | Committed | errno | First GET max s | All GET max s |")
print("|---|---:|---:|---:|---:|---|---:|---:|")
for case in cases:
    group = [r for r in rows if r["case"] + str(r.get("live", "")) == case]
    stats = [sum(r[k] for r in group) for k in ("attempted", "forwarded", "committed")]
    codes = ",".join(map(str, sorted({r["errno"] for r in group})))
    times = [max(r[k] for r in group) for k in ("first_s", "all_s")]
    print("| " + " | ".join(map(str, [case, len(group), *stats, codes, *times])) + " |")
