"""Reject accidental mixing of old and rebuilt artifacts."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase, main
from arm_replay import replay, w17
from arm_confirm import ROOT, confirm


class Confirmation(TestCase):
    def test_old_archives_fail_new_pins(self):
        for suite in ("w16", "w17"):
            with self.subTest(suite=suite), redirect_stdout(StringIO()):
                batch = confirm(suite)[0]
                with self.assertRaisesRegex(AssertionError, "unexpected ARM64 binaries"):
                    replay(suite, False, expected=(batch["base"], batch["digest"]))

    def test_wrong_layout(self):
        with redirect_stdout(StringIO()), self.assertRaises(AssertionError):
            replay("w16", False, archive=ROOT / "volume.jsonl.gz")

    def test_cross_controls(self):
        with redirect_stdout(StringIO()):
            batches = confirm("cross")
            self.assertNotEqual(batches[0]["digest"],confirm("w17")[0]["digest"])
            for mode in ("parallel","read16"):
                batch = batches.pop()
                row = next(r for r in batch["samples"] if r["variant"]==mode)
                row["requests"] += 4 if mode=="read16" else -4
                with self.subTest(mode=mode), self.assertRaises(AssertionError):
                    w17(batch, True)

    def test_archive_separation(self):
        with redirect_stdout(StringIO()):
            original = replay("extended", False)
            rerun = confirm("extended")
        self.assertTrue({b["run"] for b in original}.isdisjoint(b["run"] for b in rerun))
        self.assertEqual(original[0]["base"],rerun[0]["base"])
        self.assertNotEqual(original[0]["digest"],rerun[0]["digest"])


if __name__ == "__main__":
    main()
