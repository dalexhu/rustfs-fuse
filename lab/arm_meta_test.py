"""Reject mixed builds, missing barriers, excessive concurrency and raw paths."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from unittest import TestCase, main

import arm_meta
import arm_xl
import arm_tail
from sync_role import classify


class Meta(TestCase):
    @classmethod
    def setUpClass(cls):
        with redirect_stdout(StringIO()):
            cls.fuse=arm_meta.replay()
            cls.xl=arm_xl.replay()
            cls.tail=arm_tail.replay()
        assert len({b["run"] for b in cls.fuse+cls.xl+cls.tail})==19

    def test_repeated_trial(self):
        batches=deepcopy(self.fuse)
        batches[2]["run"]=batches[0]["run"]
        with self.assertRaises(AssertionError):
            arm_meta.validate(batches)

    def test_wrong_binary(self):
        batches=deepcopy(self.fuse)
        batches[0]["digest"]=batches[-1]["digest"]
        with self.assertRaises(AssertionError):
            arm_meta.validate(batches)

    def test_extra_part(self):
        batches=deepcopy(self.fuse)
        next(r for r in batches[-1]["samples"] if r["variant"]=="slots")["part_peak"]=3
        with self.assertRaises(AssertionError):
            arm_meta.validate(batches)

    def test_changed_window(self):
        batches=deepcopy(self.fuse)
        batches[-1]["samples"][0].update(upload=8<<20,copied=56<<20)
        with self.assertRaises(AssertionError):
            arm_meta.validate(batches)

    def test_private_labels(self):
        for path,role in [("/data/.rustfs.sys/tmp/u/xl.meta","meta_tmp"),
                          ("/data/b/probe/xl.meta","meta_object"),("/data/b/o/xl.meta","meta_other")]:
            self.assertEqual(classify(f"fdatasync(3<{path}>)",True),role)
            self.assertEqual(classify(f"fdatasync(3<{path}>)"),"meta")
        batches=deepcopy(self.xl)
        batches[0]["samples"][-1]["nodes"][0]["roles"][0]="/data/private"
        with self.assertRaises(AssertionError):
            arm_xl.validate(batches)

    def test_tail_copy(self):
        batches=deepcopy(self.tail)
        next(r for r in batches[0]["samples"] if r["variant"]=="tail")["requests"]+=1
        with self.assertRaises(AssertionError):
            arm_tail.validate(batches)

    def test_wrong_writer(self):
        data=deepcopy(self.xl)
        data[-1]["samples"][0]["route"]="A"
        with self.assertRaises(AssertionError):
            arm_xl.validate(data)

    def test_spread(self):
        self.assertEqual(arm_xl.metrics([(3,8,"a"),(6,10,"b"),(6,11,"c"),(4,5,"d")]),
                         [.003,.005,.008,.003,.006])

    def test_extra_sync_filtered(self):
        rows=self.xl[0]["samples"]
        row=deepcopy(next(r for r in rows if arm_xl.waves(r)))
        node=row["nodes"][0]
        node["sync"].append([0,2,"fdatasync"])
        node["roles"].append("meta_other")
        self.assertIsNone(arm_xl.waves(row))


if __name__=="__main__":
    main()
