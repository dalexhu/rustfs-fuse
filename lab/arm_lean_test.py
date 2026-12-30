"""Check ordering, byte counts, storage placement and phase validation offline."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase, main

from arm_lean import early, replay, storage, w17


class Lean(TestCase):
    def setUp(self):
        with redirect_stdout(StringIO()):
            self.batches = replay()

    def test_early_order(self):
        batch = self.batches[0]
        batch["samples"][0]["variant"] = "early"
        with self.assertRaises(ValueError):
            early(batch)

    def test_guard_length(self):
        batch = self.batches[8]
        batch["samples"].pop()
        with self.assertRaises(AssertionError):
            early(batch)

    def test_missing_probe_or_download(self):
        for rep,b in enumerate(self.batches[6:8]):
            r=next(row for row in b["samples"] if row["rep"]==rep and row["variant"]=="park")
            r["download"] ^= 64<<20
            with self.subTest(rep=rep), self.assertRaises(AssertionError):
                w17(b,park=True)

    def test_wrong_medium(self):
        batch=self.batches[12]
        batch["media"]=["tmpfs"]
        with self.assertRaises(AssertionError):
            storage(batch,"single",1)

    def test_missing_node(self):
        batch=self.batches[14]
        batch["samples"][1]["nodes"].pop()
        with self.assertRaises(AssertionError):
            storage(batch,"memory",1)


if __name__=="__main__":
    main()
