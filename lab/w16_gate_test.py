"""Offline checks of the ordinary-build gate. No live S3 or FUSE required."""
import copy
from random import Random
import unittest
from unittest.mock import patch

from summarize_w16 import AMD64, DIGEST, LIMIT as LARGE, MIB, OPS, ROUTES, SAFETY, SIZES
import w16_gate
from w16_gate import SAVES, VARIANTS, WARMUP, change, decide, judge, matrix, rank


def noise(rng):
    """Skewed save times in ns, matching the p95 spread between identical native builds."""
    return int(2e7 * rng.lognormvariate(0, .35))


def cells(seed=1):
    rng = Random(seed)
    return {(r, op, z): {v: [[noise(rng) for _ in range(SAVES)] for _ in range(2)] for v in VARIANTS}
            for r in ROUTES for op in OPS for z in SIZES}


def scale(data, variant, factor, only=lambda key: True):
    for key, runs in data.items():
        if only(key):
            runs[variant] = [[x * factor for x in r] for r in runs[variant]]
    return data


@patch.object(w16_gate, "DRAWS", 200)
class Verdict(unittest.TestCase):
    def test_identical_builds_pass(self):
        self.assertEqual(decide(cells())[0], "PASS")

    def test_one_slow_cell_fails(self):
        slow = ("A", "byte", MIB)
        verdict, twin, new = decide(scale(cells(), "w16", 1.3, lambda k: k == slow))
        self.assertEqual((verdict, twin[0]), ("FAIL", "PASS"))
        self.assertEqual([r["key"] for r in new[1] if r["regressed"]], [slow])

    def test_uniform_ten_percent_is_not_accepted(self):
        self.assertNotEqual(judge(scale(cells(), "w16", 1.1), "w16")[0], "PASS")

    def test_a_shifted_twin_invalidates_even_a_fast_build(self):
        data = scale(scale(cells(), "w16", .5), "twin", 1.3)
        self.assertEqual(decide(data)[0], "INVALID")

    def test_rounds_are_not_pooled(self):
        # A host twice as slow in round two must not change a paired comparison.
        old, new = (cells()["N1", "byte", MIB][v] for v in ("base", "w16"))
        for k in (rank(.5), rank(.95)):
            slow = [[r[0], [2 * x for x in r[1]]] for r in (old, new)]
            self.assertAlmostEqual(change(old, new, k), change(*slow, k))

    def test_nearest_rank(self):
        self.assertEqual((rank(.5) + 1, rank(.95) + 1), (60, 114))


def record(route, op, number, index):
    meta = dict(route=route, op=op, round=number, run=f"rff-{index:016x}",
                backends={"N1": None, "A": 1, "proxy": 4}[route], cleanup=True, workflow="1",
                attempt="1", commit="c"*40, digest="a"*64, kernel="6.1", image=AMD64)
    if op == "safety":
        return dict(meta, samples=SAFETY)
    out = []
    for size in SIZES:
        new = {"empty": 0, "short": 4096, "rewrite": size, "byte": size}[op]
        for rep in range(WARMUP + SAVES):
            for v in list(w16_gate.permutations(VARIANTS))[(rep + 3*number) % 6]:
                skip = v == "w16" and op != "byte"
                down = 0 if skip else size
                calls = dict(HEAD200=2, GET200=2, PUT200=1)
                calls.update(dict(GET304=1) if skip else dict(GET206=(size + MIB - 1)//MIB))
                out.append(dict(run=meta["run"], route=route, round=number, variant=v, op=op,
                                digest="a"*64 if v == "w16" else DIGEST, size=size, rep=rep,
                                roles=dict(target=dict(download=down, upload=new, http=down+new+9, calls=calls),
                                           bucket=dict(download=0, upload=0, http=9, calls=dict(GET200=1))),
                                ns=dict(open=1, write=1, sync=1, close=1, total=4), rss_kib=1,
                                stage_bytes=1, verified=new, logical=1 if op == "byte" else new))
    return dict(meta, samples=out)


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        jobs = [(r, op, n) for r in ROUTES for op in (*OPS, "safety") for n in (1, 2)]
        cls.records = [record(*job, i) for i, job in enumerate(jobs)]

    def test_complete(self):
        got = matrix(self.records)
        self.assertEqual(len(got), 36)
        self.assertTrue(all(len(r) == SAVES for c in got.values() for v in c.values() for r in v))

    def test_rejects_damaged_evidence(self):
        def broken(change):
            first = copy.deepcopy(self.records[0])
            change(first["samples"])
            return [first, *self.records[1:]]
        twin = next(i for i, s in enumerate(self.records[0]["samples"]) if s["variant"] == "twin")
        for name, change in {
            "missing": lambda s: s.pop(),
            "order": lambda s: s.insert(0, s.pop(1)),
            "twin ran the new build": lambda s: s[twin].update(digest="a"*64),
            "relabelled": lambda s: s[twin].update(variant="base"),
            "trace from a timing build": lambda s: s[0].update(trace={}),
        }.items():
            with self.subTest(name), self.assertRaises(ValueError):
                matrix(broken(change))
        with self.assertRaises(ValueError):
            matrix(self.records[:-1])


if __name__ == "__main__":
    unittest.main()
