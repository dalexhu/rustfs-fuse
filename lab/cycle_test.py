"""Negative tests for the paired open and complete edit reports."""
import gzip
from pathlib import Path
import unittest
from cycle_check import samples, faults, parse
from summarize_w16 import sample


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.batch = parse(Path("docs/w17/cycle.jsonl").read_text().splitlines()[0])

    def test_traffic_and_time(self):
        samples(self.batch)
        row = self.batch["samples"][11]
        for key in ("download","copied","ns","open_ns","close_ns","requests"):
            with self.subTest(key=key):
                row[key] += 1
                with self.assertRaises(AssertionError):
                    samples(self.batch)
                row[key] -= 1

    def test_counters(self):
        self.batch["samples"][0]["nodes"][0]["cpu_us"]=-1
        with self.assertRaises(AssertionError):
            samples(self.batch)

    def test_wrong_recovery(self):
        faults(self.batch)
        checks = self.batch["checks"]
        for i in range(2,14):
            original=checks[i]
            checks[i]=original[:-1]+str(1-int(original[-1]))
            with self.assertRaises(AssertionError):
                faults(self.batch)
            checks[i]=original

    def test_open_bounds(self):
        with gzip.open("docs/w16/direct.jsonl.gz","rt") as f:
            b=next(r for r in map(parse,f) if r["op"]=="rewrite")
        for variant in ("paired","w16"):
            row=next(r for r in b["samples"] if r["variant"]==variant)
            sample(row,b,row["size"],row["rep"],variant,True,"direct")
            row["opening"]["temp"]=row["opening"]["overlap"]+1
            with self.assertRaisesRegex(ValueError,"invalid open phases"):
                sample(row,b,row["size"],row["rep"],variant,True,"direct")


if __name__=="__main__":
    unittest.main()
