"""Reject mixed, missing or duplicate trials and recheck each first read."""
from collections import Counter
from hashlib import sha256
from itertools import combinations, product
import json
import sys

pairs = ["".join(p) for p in combinations("ABCD", 2)]
pending = {f"{p}-{m}-{o}-{i}" for p, m, o, i in
           product(pairs, ("create", "replace"), ("PP", "MM", "PM"), range(10))}
counts = Counter()
runs = set()
if not __debug__:
    raise SystemExit("Requires assertions")
with open(sys.argv[1], encoding="utf-8") as source:
    for line in source:
        row = json.loads(line)
        runs.add(row["run"])
        key = row["key"]
        pending.remove(key)
        pair, mode, ops, n = key.split("-")
        order = pair[::-1] if int(n) % 2 else pair
        assert row["order"] == order and row["ok"], key
        codes = [r[0] for r in row["replies"]]
        assert sorted(codes) in ([200, 409], [200, 412]), key
        winner = codes.index(200)
        etag = row["replies"][winner][2]
        data = (key + order[winner]).encode()
        expected = [etag, etag, len(data), len(data), sha256(data).hexdigest()]
        assert etag and expected == row["expected"] and row["reads"] == [expected]*4, key
        counts[pair, max(codes)] += 1
assert not pending and len(runs) == 1
print("| Pair / 节点对 | 200 + 412 | 200 + 409 | GET | HEAD |")
print("| --- | ---: | ---: | ---: | ---: |")
for p in pairs:
    print(f"| {p} | {counts[p,412]} | {counts[p,409]} | 240 | 240 |")
