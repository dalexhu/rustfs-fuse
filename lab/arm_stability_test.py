"""Fail closed on missing rounds, dropped barriers or invalid attribution."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase, main

import arm_costs
import arm_stability


class Stability(TestCase):
    def setUp(self):
        with redirect_stdout(StringIO()):
            self.fuse=arm_stability.replay()
            self.costs=arm_costs.replay()
        assert {b["run"] for b in self.fuse}.isdisjoint(b["run"] for b in self.costs)

    def test_overlap_not_double_counted(self):
        row=dict(nodes=[dict(sync=[[5,20,"fsync"],[25,30,"fsync"]]),
                        dict(sync=[[10,22,"fdatasync"],[11,17,"fsync"]])])
        self.assertEqual(arm_costs.union(row),22)
        self.assertEqual(arm_costs.union(row,"fsync"),20)

    def test_reused_cluster(self):
        self.fuse[-1]["run"]=self.fuse[0]["run"]
        with self.assertRaises(AssertionError):
            arm_stability.validate(self.fuse)

    def test_wrong_binary(self):
        self.fuse[0]["digest"]=self.fuse[4]["digest"]
        with self.assertRaises(AssertionError):
            arm_stability.validate(self.fuse)

    def test_unverified_staging(self):
        self.fuse[0]["samples"][0]["dirs"][0]=0
        with self.assertRaises(ValueError):
            arm_stability.validate(self.fuse)

    def test_missed_probe(self):
        row=next(r for r in self.fuse[4]["samples"] if r["variant"]=="park" and r["rep"]==4)
        row["requests"]-=1
        with self.assertRaises(AssertionError):
            arm_stability.validate(self.fuse)

    def test_missing_server(self):
        self.costs[2]["samples"][3]["nodes"].pop()
        with self.assertRaises(AssertionError):
            arm_costs.validate(self.costs[2],"ram4",1)

    def test_trace_in_control(self):
        self.costs[0]["samples"][0]["nodes"][0]["sync"]=[[0,1,"fsync"]]
        with self.assertRaises(AssertionError):
            arm_costs.validate(self.costs[0],"single",1)

    def test_outside_request(self):
        self.costs[0]["samples"][33]["nodes"][0]["sync"]=[[1,10**12,"fsync"]]
        with self.assertRaises(AssertionError):
            arm_costs.validate(self.costs[0],"single",1)


if __name__=="__main__":
    main()
