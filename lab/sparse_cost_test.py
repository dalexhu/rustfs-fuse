"""Offline checks for the compact, sweep and W16 matched controls."""
import copy
import gzip
from pathlib import Path
import unittest

from sparse_cost import fuse, parse, sweep
from summarize_w16 import matrix

DOCS = Path(__file__).resolve().parents[1]/"docs"


class Evidence(unittest.TestCase):
    def test_compact(self):
        b = parse((DOCS/"w17/compact.jsonl").read_text().splitlines()[0])
        self.assertEqual(len(fuse(b)["compact"]), 30)
        for field, bad in (("requests", 15),("upload", 8 << 20),
                           ("copied", 56 << 20), ("sync_ns", 0), ("offset", 0)):
            damaged = copy.deepcopy(b)
            first = next(r for r in damaged["samples"] if r["variant"] == "compact")
            first[field] = bad
            with self.subTest(field=field), self.assertRaises(AssertionError):
                fuse(damaged)

    def test_minimal(self):
        b = parse((DOCS/"w17/minimal.jsonl").read_text().splitlines()[0])
        self.assertEqual(len(fuse(b, minimal=True)["minimal"]), 30)
        with self.assertRaises(AssertionError):
            fuse(b)
        row = next(r for r in b["samples"] if r["variant"] == "minimal")
        row["requests"] += 1
        with self.assertRaises(AssertionError):
            fuse(b, minimal=True)

    def test_small_is_not_full_matrix(self):
        with gzip.open(DOCS/"w16/small.jsonl.gz","rt") as f:
            records = [parse(l) for l in f]
        self.assertEqual(len(matrix(records, journal="eager")),48)
        with self.assertRaises(ValueError):
            matrix(records, journal="pipeline")

    def test_encoding_and_batches(self):
        b = parse((DOCS/"server/sweep.jsonl").read_text().splitlines()[2])
        self.assertEqual(len(list(sweep(b))), 6)
        for field, bad in (("parts", 1), ("times", [1]), ("width", 8),
                           ("stages", [{}, {}, {}, {}]), ("nodes", [])):
            damaged = copy.deepcopy(b)
            damaged["samples"][65][field] = bad
            with self.subTest(field=field), self.assertRaises(AssertionError):
                list(sweep(damaged))

    def test_pipeline(self):
        with gzip.open(DOCS/"w16/pipeline.jsonl.gz","rt") as f:
            records = [parse(l) for l in f]
        self.assertEqual(len(matrix(records,journal="pipeline")),72)
        row = next(r for b in records if b["op"] != "safety"
                   for r in b["samples"] if r["variant"] == "w16")
        row["policy"] = "journal"
        with self.assertRaisesRegex(ValueError, "journal mode"):
            matrix(records, journal="pipeline")
        row["policy"] = "pipeline"
        row["trace"]["prepare"] = row["trace"]["guards"]-1
        with self.assertRaisesRegex(ValueError, "phase timings"):
            matrix(records, journal="pipeline")


if __name__ == "__main__":
    unittest.main()
