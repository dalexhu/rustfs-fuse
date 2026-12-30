"""Reject misleading transport measurements, even if timing looks good."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase, main

from arm_transfer import put_trial, replay, w17


class Transfer(TestCase):
    def setUp(self):
        with redirect_stdout(StringIO()):
            self.runs = replay()

    def test_cold_and_warm_bytes(self):
        for batch,rep in zip(self.runs[-2:], (0,1)):
            row = next(r for r in batch["samples"] if r["variant"]=="reuse" and r["rep"]==rep)
            row["download"] ^= 64<<20
            with self.subTest(rep=rep), self.assertRaises(AssertionError):
                w17(batch,reuse=True)

    def test_missing_probe(self):
        batch = self.runs[-1]
        next(r for r in batch["samples"] if r["variant"]=="reuse" and r["rep"]==3)["requests"] -= 1
        with self.assertRaises(AssertionError):
            w17(batch,reuse=True)

    def test_put_barrier_and_order(self):
        a,b = self.runs[:2]
        a["samples"][0]["dirs"][0]=0
        b["samples"][0],b["samples"][1]=b["samples"][1],b["samples"][0]
        for batch in (a,b):
            with self.subTest(route=batch["route"]), self.assertRaises(ValueError):
                put_trial(batch)


if __name__=="__main__":
    main()
