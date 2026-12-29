"""Malformed timing and payload evidence must fail the report replay."""
from copy import deepcopy
import gzip
from pathlib import Path
import unittest

from cycle_check import parse, samples, faults
from summarize_w16 import sample


class Evidence(unittest.TestCase):
    def test_barriers(self):
        with gzip.open("docs/w16/barrier.jsonl.gz","rt") as src:
            group = next(b for b in map(parse,src) if b["op"]=="byte")
        r = next(s for s in group["samples"] if s["variant"]=="w16")

        def verify(s):
            sample(s,group,r["size"],r["rep"],"w16",True,"barrier")

        verify(r)
        for key, value in (("dirs",[1,1,0]),("dirs",[1,1,10**15]),("first",[1,0]),
                           ("upstream_ms",[9,1]),("policy","direct")):
            with self.subTest(key=key),self.assertRaises(ValueError):
                verify(dict(r,**{key:value}))

    def test_worker_cleanup(self):
        groups=list(map(parse,Path("docs/w17/cleanup.jsonl").read_text().splitlines()))
        self.assertEqual([b["route"] for b in groups],["N1","A","proxy"])
        self.assertEqual(len(set(b["run"] for b in groups)),3)
        self.assertEqual(len(set(b["digest"] for b in groups)),1)
        for b in groups:
            self.assertEqual(b["architecture"],"linux/arm64")
            self.assertRegex(b["digest"],"^[a-f0-9]{64}$")
            faults(b)

    def test_bulk(self):
        b = parse(Path("docs/w17/bulk.jsonl").read_text().splitlines()[0])
        samples(b,True)
        for field in ("requests","copied","upload","download","ns"):
            bad = deepcopy(b)
            row = next(r for r in bad["samples"] if r["variant"]=="bulk")
            row[field]+=1
            with self.subTest(field=field),self.assertRaises(AssertionError):
                samples(bad,True)


if __name__=="__main__":
    unittest.main()
