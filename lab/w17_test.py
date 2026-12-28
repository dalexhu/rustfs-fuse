"""Recheck saved W17 measurements and ensure bad runs cannot pass by omission."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
import unittest

from w17_check import parse, report

ROOT = Path(__file__).resolve().parents[1] / "docs" / "w17"


def read(stem):
    return [parse(line) for line in (ROOT / (stem + ".jsonl")).read_text().splitlines()]


def summary(data, budget=False):
    with redirect_stdout(StringIO()) as output:
        report(data, budget)
    return output.getvalue()


class Evidence(unittest.TestCase):
    def test_summary_and_distinct_runs(self):
        seen = set()
        for stem in ("local", "native-1", "native-2"):
            data = read(stem)
            self.assertEqual(summary(data), (ROOT / (stem + ".md")).read_text())
            for batch in data:
                self.assertNotIn(batch["run"], seen)
                seen.add(batch["run"])

    def test_missing_and_extra(self):
        base = read("native-1")
        for field in ("extra", "missing", "cleanup", "identity", "pending"):
            batches = deepcopy(base)
            rows = batches[0]["rows"]
            if field == "extra":
                rows.append(rows[-1])
            elif field == "missing":
                rows.pop()
            elif field == "cleanup":
                batches[0]["cleanup"] = False
            elif field == "identity":
                rows[0]["run"] = batches[1]["run"]
            else:
                rows[-1]["pending"] = 1
            with self.subTest(field=field), self.assertRaises((AssertionError, StopIteration)):
                summary(batches)

    def test_corrupt(self):
        for case, field, bad in [
            ("source", "reply", [200, None, None]), ("target", "reply", [200, None, None]),
            ("invalid", "reply", [200, None, None]), ("race", "reads", []),
            ("race", "replies", [[200, None, None]] * 2), ("fault", "attempts", 2),
            ("fault", "draft", None), ("bench", "download", 0), ("bench", "sent", {}),
            ("bench", "ns", 0), ("bench", "sha256", "0" * 64),
        ]:
            data = read("native-1")
            row = next(r for r in data[0]["rows"] if r["case"] == case)
            row[field] = bad
            with self.subTest(case=case, field=field), self.assertRaises(AssertionError):
                summary(data)

    def test_budget(self):
        data = read("native-1")
        for batch in data:
            for r in batch["rows"]:
                if r["case"] == "bench":
                    r["ns"] = 110 if r["mode"] == "copy" else 100
        summary(data, budget=True)
        for r in data[0]["rows"]:
            if r["case"] == "bench" and r["mode"] == "copy":
                r["ns"] += 1
        with self.assertRaises(SystemExit):
            summary(data, budget=True)


if __name__ == "__main__":
    unittest.main()
