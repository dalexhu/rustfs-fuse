"""Reject invalid ordering, stale manifests and inconsistent copy geometry."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from unittest import main, TestCase

import arm_dispatch as client
import arm_prepare as server
from sync_role import creation


class Dispatch(TestCase):
    @classmethod
    def setUpClass(cls):
        with redirect_stdout(StringIO()):
            cls.fuse=client.replay()
            cls.io=server.replay()
        assert len({b["run"] for b in cls.fuse+cls.io})==19

    def test_changed_client(self):
        batches=deepcopy(self.fuse)
        batches[0]["digest"]=batches[-1]["digest"]
        with self.assertRaises(AssertionError):
            client.validate(batches)

    def test_wrong_copy_boundaries(self):
        batches=deepcopy(self.fuse)
        next(r for r in batches[-1]["samples"] if r["variant"]=="interior")["bounds"][1][0]+=1
        with self.assertRaises(AssertionError):
            client.validate(batches)

    def test_wrong_location(self):
        batches=deepcopy(self.fuse)
        batches[-1]["samples"][1]["offset"]=64*(1<<20)-1
        with self.assertRaises(AssertionError):
            client.validate(batches)

    def test_missing_draft_sync(self):
        batches=deepcopy(self.fuse)
        next(r for r in batches[0]["samples"] if r["variant"]=="ahead")["trace"]["sync"]=0
        with self.assertRaises(AssertionError):
            client.validate(batches)

    def test_path_labels(self):
        template='0.123 openat(AT_FDCWD, "file", O_RDWR|O_CREAT, 0600) = 5</data/.rustfs.sys/tmp/a/part.1> <0.000001>'
        self.assertEqual(creation(template),"part")
        self.assertEqual(creation(template.replace("part.1","xl.meta")),"meta_tmp")
        self.assertIsNone(creation(template.replace("O_RDWR","O_RDONLY")))
        self.assertIsNone(creation(template.replace("part.1","other")))

    def test_wrong_writer(self):
        batches=deepcopy(self.io)
        batches[-1]["samples"][0]["route"]="B"
        with self.assertRaises(AssertionError):
            server.validate(batches)

    def test_ambiguous_stage(self):
        node=dict(create=[[0,2,"part"]],sync=[[3,4,"fdatasync"],[5,6,"fdatasync"],[7,8,"fdatasync"]],
                  roles=["part","meta_tmp","meta_object"])
        self.assertEqual(server.stages(node),(3,4,5,6,7,8))
        node["create"].append([1,2,"part"])
        self.assertIsNone(server.opening(node))
        node["sync"].append([9,10,"fdatasync"])
        node["roles"].append("part")
        self.assertIsNone(server.stages(node))


if __name__=="__main__":
    main()
