"""Negative tests for W15. Recheck packed public evidence without Docker."""
import copy
import gzip
from pathlib import Path
import unittest

from summarize_w15 import ROUTES, aggregate, checked, parse
from w15_cases import DIGEST, GROUPS, cases, edits, LIMIT, PART


class Model(unittest.TestCase):
    def test_matrix(self):
        cells = [key for group in GROUPS for key in cases(group)]
        self.assertEqual(len(set(cells)), 37)
        self.assertEqual(len(cells) * len(ROUTES) * 2 * 30, 6660)
        for op, size in cells:
            for rep in range(33):
                changes = edits(op, size, rep)
                for pos, n in changes:
                    self.assertTrue(0 <= pos < pos+n <= LIMIT)
                if op == "boundary":
                    self.assertTrue(pos < PART < pos + n)
                if op == "scatter" and size == LIMIT:
                    self.assertEqual(len({offset // PART for offset, _ in changes}), 4)

    def test_duplicate_fields(self):
        with self.assertRaises(AssertionError):
            parse('{"op":"empty","op":"byte"}')

    def test_synthetic(self):
        sample = dict(mode="full", digest=DIGEST, op="byte", size=4096, rep=0, logical=1,
                      route="N1", round=1, group="random", run="rff-0000000000000000",
                      ns=dict(open=1000, write=500, sync=2000, close=10, total=3510),
                      roles={"target": dict(download=4096, upload=4096, http=8500,
                                            calls={"GET206": 1, "PUT200": 1})},
                      rss_kib=4000, stage_bytes=4096, verified=4096)
        self.assertEqual(checked(sample, "byte", 4096)["D"], 4096)
        for field, bad in (("digest", "0"*64), ("mode", "smoke"), ("verified", 0),
                           ("logical", 0), ("stage_bytes", -1)):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                checked(dict(sample, **{field: bad}), "byte", 4096)
        for field, bad in (("download", 0), ("upload", 1), ("http", 0),
                           ("calls", {"PUT200": 2}), ("calls", {"PUT500": 1})):
            row = copy.deepcopy(sample)
            row["roles"]["target"][field] = bad
            with self.subTest(field=field), self.assertRaises(AssertionError):
                checked(row, "byte", 4096)


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "docs/w15/raw.jsonl.gz"
        with gzip.open(path, "rt") as f:
            cls.records = [parse(line) for line in f]

    def test_complete(self):
        self.assertEqual(len(aggregate(self.records)), 222)

    def test_mixed_or_missing(self):
        head, *tail = self.records
        samples = head["samples"]
        for replacement in [dict(head, cleanup=False), dict(head, attempt="99999"),
                            dict(head, nodes={}), dict(head, run=tail[0]["run"]),
                            dict(head, samples=samples[1:]), dict(head, samples=[samples[1]]+samples[1:]),
                            dict(head, samples=samples+[samples[-1]])]:
            with self.assertRaises((AssertionError, KeyError, StopIteration)):
                aggregate([replacement] + tail)
        with self.assertRaises(AssertionError):
            aggregate(tail)


if __name__ == "__main__":
    unittest.main()
