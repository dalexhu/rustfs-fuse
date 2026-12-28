"""Offline checks of the W17 FUSE evidence and performance policy."""
import contextlib
import copy
import io
from pathlib import Path
import unittest

from w17_client_check import parse, report


def quiet(data, parallel=False):
    with contextlib.redirect_stdout(io.StringIO()):
        return report(data, parallel)


class ClientChecks(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "docs/w17/client.jsonl"
        self.data = [parse(s) for s in path.read_text().splitlines()]

    def test_matrix(self):
        quiet(self.data)
        for rows in (self.data[1:], self.data + self.data[:1]):
            with self.assertRaises((AssertionError, KeyError)):
                quiet(rows)

    def test_mismatch(self):
        for key, bad in (("download", 1), ("copied", 1), ("upload", 10), ("rep", -1),
                         ("offset", 100), ("requests", 0), ("sync_ns", 0)):
            rows = copy.deepcopy(self.data)
            rows[0]["samples"][0][key] = bad
            with self.subTest(key=key), self.assertRaises(AssertionError):
                quiet(rows)

    def test_identity_and_cleanup(self):
        for key, bad in (("checks", []), ("digest", "0"*64), ("workflow", "0"),
                         ("run", self.data[1]["run"])):
            with self.subTest(key=key), self.assertRaises(AssertionError):
                quiet([dict(self.data[0], **{key: bad})]+self.data[1:])

    def test_budget(self):
        for sample in self.data[0]["samples"]:
            sample["ns"] = 1100 if sample["variant"] == "copy" else 1000
            sample["sync_ns"] = 100
        self.assertNotIn(("N1", 1), quiet(self.data))
        for sample in self.data[0]["samples"]:
            if sample["variant"] == "copy":
                sample["ns"] += 1
        self.assertIn(("N1", 1), quiet(self.data))


class ParallelChecks(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "docs/w17/parallel.jsonl"
        self.data = [parse(s) for s in path.read_text().splitlines()]

    def test_require_all_variants(self):
        quiet(self.data, True)
        with self.assertRaises(AssertionError):
            quiet(self.data)
        rows = self.data[0]["samples"]
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(AssertionError):
            quiet(self.data, True)

    def test_bound_and_overlap(self):
        for variant, bad in (("base", 1), ("copy", 2), ("parallel", 1), ("parallel", 5)):
            changed = copy.deepcopy(self.data)
            for sample in changed[0]["samples"]:
                if sample["variant"] == variant:
                    sample["overlap"] = bad
            with self.subTest(variant=variant, bad=bad), self.assertRaises(AssertionError):
                quiet(changed, True)

    def test_budget_uses_put_reference(self):
        for sample in self.data[0]["samples"]:
            sample["ns"] = {"base": 1000, "copy": 2000, "parallel": 1100}[sample["variant"]]
            sample["sync_ns"] = 100
        self.assertNotIn(("N1", 1), quiet(self.data, True))
        for sample in self.data[0]["samples"]:
            if sample["variant"] == "parallel":
                sample["ns"] += 1
        self.assertIn(("N1", 1), quiet(self.data, True))


if __name__ == "__main__":
    unittest.main()
