"""Reject missing evidence, mixed controls and isolated budget failures."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import unittest

from stability import replay, summary
from pipeline_check import load
from summarize_w16 import sample, parse
import gzip


class StabilityTests(unittest.TestCase):
    def test_single_bad_round_blocks_all(self):
        rows = [(str(i), route, rnd, 100, 100, 110, 1, 1, 109)
                for i in range(3) for route in ("N1","A","proxy") for rnd in (1,2)]
        with redirect_stdout(StringIO()):
            self.assertEqual(summary(rows), 0)
            rows[-1] = (*rows[-1][:5], 111, 1, 1, 110)
            self.assertEqual(summary(rows), 1)

    def test_duplicate_run(self):
        with self.assertRaisesRegex(ValueError, "distinct"):
            replay(Path("."), ["1","2","1"], "a"*40)

    def test_paired_policy(self):
        with gzip.open("docs/w16/paired.jsonl.gz", "rt") as f:
            batch = next(b for b in map(parse,f) if b["op"] != "safety")
        for variant, policy in (("data","paired"),("w16","data")):
            row = next(r for r in batch["samples"] if r["variant"] == variant)
            row["policy"] = policy
            with self.assertRaisesRegex(ValueError, "unexpected journal mode"):
                sample(row,batch,row["size"],row["rep"],variant,True,"paired")

    def test_two_controls(self):
        cells = load("docs/w16/paired.jsonl.gz","paired")
        self.assertEqual(len(cells),48)
        for cell in cells.values():
            self.assertEqual(set(cell),{"base","data","w16"})


if __name__ == "__main__":
    unittest.main()
