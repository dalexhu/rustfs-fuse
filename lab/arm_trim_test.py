"""Ensure the saved samples verify the intended optimizations."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from unittest import TestCase, main

import arm_roles
import arm_trim
from sync_role import classify


class Trim(TestCase):
    @classmethod
    def setUpClass(cls):
        with redirect_stdout(StringIO()):
            cls.fuse=arm_trim.replay()
            cls.roles=arm_roles.replay()
        assert {b["run"] for b in cls.fuse}.isdisjoint(b["run"] for b in cls.roles)

    def test_missing_flush(self):
        data=deepcopy(self.fuse)
        next(r for r in data[0]["samples"] if r["variant"]=="pool")["trace"]["sync"]=0
        with self.assertRaises(AssertionError):
            arm_trim.validate(data)

    def test_extra_tail_copy(self):
        data=deepcopy(self.fuse)
        row=next(r for r in data[2]["samples"] if r["variant"]=="aligned" and r["rep"]==7)
        row["requests"]+=1
        with self.assertRaises(AssertionError):
            arm_trim.validate(data)

    def test_alignment(self):
        data=deepcopy(self.fuse)
        row=next(r for r in data[2]["samples"] if r["variant"]=="aligned")
        row.update(upload=5<<20,copied=59<<20)
        with self.assertRaises(AssertionError):
            arm_trim.validate(data)

    def test_path_filter(self):
        for path,role in [("/data/.rustfs.sys/tmp/id/xl.meta","meta"),
                          ("/data/private/part.1","part"),("/data/private","other")]:
            self.assertEqual(classify(f"fsync(1<{path}>)"),role)
        self.assertEqual(classify("fsync(1)"),"unknown")

    def test_bad_roles(self):
        for value in [[],["/private"]]:
            data=deepcopy(self.roles)
            roles=data[0]["samples"][-1]["nodes"][0]["roles"]
            roles[:]=value*len(roles)
            with self.assertRaises(AssertionError):
                arm_roles.validate(data)

    def test_exclusive_time(self):
        row=dict(nodes=[dict(sync=[[5,20,"fsync"],[10,16,"fsync"]],roles=["tmp","tmp"]),
                        dict(sync=[[12,22,"fdatasync"]],roles=["meta"])])
        self.assertEqual(arm_roles.exposure(row,"tmp fsync"),(2,.015,.007))


if __name__=="__main__":
    main()
