"""Offline W16 validator tests. No live S3 or FUSE required."""
import copy
import gzip
from pathlib import Path
import unittest

from summarize_w16 import DIGEST, LIMIT, SIZES, evaluate, matrix, parse, sample


class Rules(unittest.TestCase):
    def setUp(self):
        self.meta = dict(run="rff-0123456789abcdef", route="N1", round=1, op="short", digest="a"*64)
        self.row = dict(self.meta, size=LIMIT, rep=0, variant="w16", verified=4096,
                        logical=4096, stage_bytes=8192, rss_kib=16000,
                        ns=dict(open=120, write=30, sync=90, close=10, total=250),
                        roles=dict(target=dict(download=0, upload=4096, http=8400,
                                               calls=dict(HEAD200=2, GET200=2, GET304=1, PUT200=1)),
                                   bucket=dict(download=0, upload=0, http=1400, calls=dict(GET200=1))))

    def validate(self, row):
        sample(row, self.meta, LIMIT, 0, "w16")

    def test_conditional_get(self):
        self.validate(self.row)
        target = self.row["roles"]["target"]
        for key, value in (("upload", 0), ("download", 1), ("http", 42),
                           ("calls", dict(target["calls"], PUT200=2)),
                           ("calls", dict(target["calls"], GET304=0, GET206=1)),
                           ("calls", dict(target["calls"], GET403=1))):
            row = copy.deepcopy(self.row)
            row["roles"]["target"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(row)

    def test_unoptimized_control(self):
        row = copy.deepcopy(self.row)
        row["variant"] = "base"
        row["digest"] = DIGEST
        target = row["roles"]["target"]
        target.update(download=LIMIT, http=LIMIT+8400, calls=dict(HEAD200=2, GET200=2, GET206=64, PUT200=1))
        sample(row, self.meta, LIMIT, 0, "base")
        target["calls"]["GET206"] += 1
        with self.assertRaises(ValueError):
            sample(row, self.meta, LIMIT, 0, "base")

    def test_sample_fields(self):
        for key, value in (("route", "A"), ("digest", DIGEST), ("run", "rff-0000000000000000"),
                           ("logical", 0), ("verified", 4095), ("round", 2), ("rep", 1),
                           ("extra", "unknown"), ("ns", dict(self.row["ns"], total=249))):
            row = dict(self.row, **{key: value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(row)
        with self.assertRaises(ValueError):
            parse('{"op":"byte","op":"rewrite"}')

    def test_gate_at_exact_limit_and_one_nanosecond_later(self):
        # Deliberately unsorted. Rank 29 determines p95, not the maximum.
        def rows(p95):
            return [{"ns": {"total": t}} for t in [999, p95] + [1]*28]
        self.assertEqual(evaluate(dict(base=rows(100), w16=rows(110))), (100, 110, True))
        self.assertEqual(evaluate(dict(base=rows(100), w16=rows(111))), (100, 111, False))
        with self.assertRaises(ValueError):
            evaluate(dict(base=rows(100), w16=rows(110)[1:]))


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with gzip.open(Path(__file__).resolve().parents[1] / "docs/w16/raw.jsonl.gz", "rt") as f:
            cls.records = [parse(line) for line in f]

    def test_complete(self):
        cells = matrix(self.records)
        self.assertEqual(len(cells), 72)
        self.assertEqual(len(self.records), 30)
        self.assertEqual(sum(len(rows) for *_, variants in cells for rows in variants.values()), 4320)
        self.assertEqual({s for _, _, _, s, _ in cells}, set(SIZES))

    def test_missing_or_mixed(self):
        first, *tail = self.records
        for broken in [tail, [first, first] + tail, [dict(first, cleanup=False)] + tail,
                       [dict(first, attempt="999999")] + tail,
                       [dict(first, backends=0)] + tail, [dict(first, run=tail[0]["run"])] + tail]:
            with self.assertRaises(ValueError):
                matrix(broken)

    def test_incomplete_safety(self):
        first = next(m for m in self.records if m["op"] == "safety")
        for broken in [first["samples"][:-1], first["samples"] + first["samples"]]:
            with self.assertRaisesRegex(ValueError, "safety"):
                matrix([dict(first, samples=broken)])

    def test_bad_pairs(self):
        first = next(m for m in self.records if m["op"] == "byte")
        rows = first["samples"]
        for broken in (rows[::-1], [rows[1], rows[0]]+rows[2:], [rows[1]]+rows[1:], rows[1:]):
            with self.assertRaisesRegex(ValueError, "pair|count"):
                matrix([dict(first, samples=broken)])


class PhaseChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with gzip.open(Path(__file__).resolve().parents[1] / "docs/w16/phases.jsonl.gz", "rt") as f:
            cls.records = [parse(line) for line in f]
        cls.meta = next(m for m in cls.records if m["op"] == "empty")
        cls.row = next(r for r in cls.meta["samples"] if r["variant"] == "serial")

    def test_three_way_pairs(self):
        cells = matrix(self.records, phases=True)
        self.assertEqual(sum(len(v) for *_, variants in cells for v in variants.values()), 6480)
        with self.assertRaises(ValueError):
            matrix(self.records)

    def test_reject_bad_phase(self):
        for k, bad in (("guards", -1), ("hash", True), ("sync", "1"), ("ack", 0),
                       ("prepare", 1), ("finish", self.row["ns"]["sync"])):
            row = copy.deepcopy(self.row)
            row["trace"][k] = bad
            with self.subTest(field=k), self.assertRaises(ValueError):
                sample(row, self.meta, row["size"], row["rep"], "serial", True)

    def test_reject_impossible_serial_overlap(self):
        row = copy.deepcopy(self.row)
        t = row["trace"]
        t["prepare"] = max(t["guards"], t["sync"] + t["read"] + t["hash"])
        with self.assertRaises(ValueError):
            sample(row, self.meta, row["size"], row["rep"], "serial", True)


if __name__ == "__main__":
    unittest.main()
