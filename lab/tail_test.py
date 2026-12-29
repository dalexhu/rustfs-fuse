"""Negative replay tests for the small-save and multipart lab controls."""
import gzip
import unittest

from sparse_cost import fuse
from summarize_w16 import matrix, parse


class TailTests(unittest.TestCase):
    def test_small_controls(self):
        with gzip.open("docs/w16/retire.jsonl.gz", "rt") as f:
            records = [parse(line) for line in f]
        rows = next(r["samples"] for r in records if r["op"] != "safety")
        control = next(r for r in rows if r["variant"] == "eager")
        control["policy"] = "retire"
        with self.assertRaisesRegex(ValueError, "unexpected journal mode"):
            matrix(records, journal="retire")
        control["policy"] = "eager"
        control["trace"]["finish"] = 0
        with self.assertRaisesRegex(ValueError, "inconsistent phase timings"):
            matrix(records, journal="retire")

    def test_data_requires_retire_control(self):
        with gzip.open("docs/w16/data.jsonl.gz", "rt") as f:
            records = [parse(line) for line in f]
        rows = next(r["samples"] for r in records if r["op"] != "safety")
        control = next(r for r in rows if r["variant"] == "retire")
        control["policy"] = "data"
        with self.assertRaisesRegex(ValueError, "unexpected journal mode"):
            matrix(records, journal="data")

    def test_edit_timings_bounded_by_write(self):
        with open("docs/w17/dsync.jsonl") as f:
            batch = parse(next(f))
        fuse(batch, dsync=True)
        for variant in ("wave", "dsync"):
            row = next(r for r in batch["samples"] if r["variant"] == variant)
            for field in ("edit_ns", "install_ns"):
                old = row[field]
                for bad in (0, row["ns"]):
                    row[field] = bad
                    with self.assertRaises(AssertionError):
                        fuse(batch, dsync=True)
                row[field] = old

    def test_wave_transfer(self):
        with open("docs/w17/wave.jsonl") as f:
            batch = parse(next(f))
        fuse(batch, wave=True)
        row = next(r for r in batch["samples"] if r["variant"] == "wave")
        for field in ("requests", "copied", "upload", "download"):
            with self.subTest(field=field):
                row[field] += 1
                with self.assertRaises(AssertionError):
                    fuse(batch, wave=True)
                row[field] -= 1


if __name__ == "__main__":
    unittest.main()
