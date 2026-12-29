"""Reject inconsistent client decisions, telemetry and persistence modes."""
import gzip
from pathlib import Path
import unittest

from commit_cost import check, decision, parse
from summarize_w16 import matrix

ROOT = Path(__file__).resolve().parents[1]/"docs"


def batch(name):
    return parse((ROOT/name).read_text().splitlines()[0])


class CostTests(unittest.TestCase):
    def test_calibration_and_refresh(self):
        self.assertEqual([decision(([], []), i) for i in range(6)], [False, True]*3)
        self.assertFalse(decision(([100]*3, [95]*3), 6))
        self.assertTrue(decision(([100]*3, [94]*3), 6))
        self.assertFalse(decision(([100]*5, [94]*5), 15, periodic=True))
        self.assertTrue(decision(([100]*5, [94]*5), 15))

    def test_smart_replay(self):
        b = batch("w17/smart.jsonl")
        check(b, False, periodic=True)
        with self.assertRaises(AssertionError):
            check(b, False)
        s = next(r for r in b["samples"] if r["variant"] == "smart")
        for key, bad in (("decision_ns", s["ns"]+1), ("copied", 1), ("requests", 15)):
            old = s[key]
            s[key] = bad
            with self.assertRaises(AssertionError):
                check(b, False, periodic=True)
            s[key] = old

    def test_server_envelope(self):
        b = batch("server/raw.jsonl")
        check(b, True)
        s = next(r for r in b["samples"] if r["op"] == "copy")
        for key, bad in (("span", s["ns"]-1), ("parts", 1), ("nodes", [])):
            old = s[key]
            s[key] = bad
            with self.assertRaises(AssertionError):
                check(b, True)
            s[key] = old
        b["samples"].pop()
        with self.assertRaises(AssertionError):
            check(b, True)

    def test_journal(self):
        with gzip.open(ROOT/"w16/journal.jsonl.gz", "rt") as f:
            rows = [parse(line) for line in f]
        self.assertEqual(len(matrix(rows, journal=True)), 72)
        s = next(r for b in rows if b["op"] != "safety"
                 for r in b["samples"] if r["variant"] == "w16")
        s["policy"] = "serial"
        with self.assertRaisesRegex(ValueError, "journal mode"):
            matrix(rows, journal=True)
        s["policy"] = "journal"
        s["trace"]["intent"] = s["ns"]["sync"]
        with self.assertRaisesRegex(ValueError, "phase timings"):
            matrix(rows, journal=True)


if __name__ == "__main__":
    unittest.main()
