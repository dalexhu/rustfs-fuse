"""Exercise the local-only replay without Docker or S3 access."""
import gzip
import unittest
from contextlib import redirect_stdout
from io import StringIO

from arm_replay import parse, w16, w17


def first(suite):
    with gzip.open(f"docs/{suite}/arm.jsonl.gz","rt") as src:
        return parse(next(src))


class ArmTest(unittest.TestCase):
    def test_base_identity(self):
        batch=first("w16")
        batch["base"]="0"*64
        with redirect_stdout(StringIO()),self.assertRaises(ValueError):
            w16(batch)

    def test_link_sync(self):
        batch=first("w16")
        row=next(s for s in batch["samples"] if s["variant"]=="w16")
        row["dirs"][0]=0
        with redirect_stdout(StringIO()),self.assertRaises(ValueError):
            w16(batch)

    def test_incomplete_request_accounting(self):
        for mode in ("wide","whole","bulk"):
            batch=first("w17")
            row=next(s for s in batch["samples"] if s["variant"]==mode)
            row["requests"]-=1
            with self.subTest(mode=mode),self.assertRaises(AssertionError):
                w17(batch)

    def test_missing_server(self):
        batch=first("w17")
        batch["samples"][0]["nodes"].pop()
        with self.assertRaises(AssertionError):
            w17(batch)


if __name__=="__main__":
    unittest.main()
