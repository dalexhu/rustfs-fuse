"""Offline candidate checks. Rebuild a complete download from committed evidence, then break it."""
from hashlib import sha256
import io
import itertools
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

from version import VERSION

LAB = Path(__file__).resolve().parent
DOCS = LAB.parent / "docs"
COMMIT = "c" * 40
NAME = f"rustfs-fuse-v{VERSION}-linux-x86_64"
REGRESSION = """lab=single RUN
regression N1 RUN
PACKAGE: OK
rustfs-fuse VERSION
scan deleted 600 remaining 0
slow PUT seconds 15.02
PASS namespace conflict identifies key
PASS streaming delete and slow conditional PUT
PASS N1 complete, no remaining mounts
PASS cleanup RUN
"""


def package(folder, version=VERSION):
    folder.mkdir()
    info = f"version={version}\ncommit={COMMIT}\ntarget=x86_64-unknown-linux-gnu\n".encode()
    archive = folder / (NAME + ".tar.gz")
    with tarfile.open(archive, "w:gz") as tar:
        for name, data in (("BUILDINFO", info), ("rustfs-fuse", b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00")):
            item = tarfile.TarInfo(f"{NAME}/{name}")
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    digest = sha256(archive.read_bytes()).hexdigest()
    (folder / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")
    return info, digest


def download(root):
    """Fill the artifact tree the review job sees, with a fresh run ID in every log."""
    info, digest = package(root / "package")
    ids = (f"rff-{n:016x}" for n in itertools.count(1))

    def simple(kind, name):
        run = next(ids)
        ending = f"PASS {name} complete, no remaining mounts\n" if kind != "gate" else ""
        return f"lab={kind} {run}\n{NAME}.tar.gz: OK\nrustfs-fuse {VERSION}\n{ending}PASS cleanup {run}\n"

    for lane in ("writes", "faults", "bench", "regression"):
        (root / lane).mkdir()
        (root / lane / "host.txt").write_text("runner=github-hosted arch=X64 vm=microsoft\n")
        for number in ("1", "2"):
            d = root / lane / number
            results = d / "results"
            results.mkdir(parents=True)
            (d / "BUILDINFO").write_bytes(info)
            (d / "pass.txt").write_text(f"7 1 {lane} {number} {COMMIT} {digest} 60\n")
            if lane == "writes":
                shutil.copy(DOCS / "w08/races.jsonl", results)
                (results / "contract.log").write_text(simple("gate", ""))
                for route in ("N1", "A", "proxy"):
                    old = (DOCS / f"w09/{route}.log").read_text().replace("0.2.0-alpha.1", VERSION)
                    run = next(ids)
                    text = re.sub("rff-[a-f0-9]{16}", run, old)
                    (results / f"{route}.log").write_text(f"lab=memory {run}\n" + text)
            elif lane == "faults":
                shutil.copy(DOCS / "w08/races.jsonl", results / "gate.jsonl")
                shutil.copy(DOCS / "w10/faults.jsonl", results)
                (results / "gate.log").write_text(simple("gate", ""))
                (results / "faults.log").write_text(simple("volumes", "A"))
            elif lane == "bench":
                shutil.copy(DOCS / "w10/bench.jsonl", results)
                for route in ("N1", "A", "proxy"):
                    (results / f"{route}.log").write_text(simple("memory", route))
            else:
                (results / "N1.log").write_text(REGRESSION.replace("RUN", next(ids))
                    .replace("PACKAGE", NAME + ".tar.gz").replace("VERSION", VERSION))
    return digest


class Candidate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "review"
        self.root.mkdir()
        self.digest = download(self.root)
        self.log = self.root / "regression/2/results/N1.log"

    def check(self):
        return subprocess.run([sys.executable, "-B", LAB / "check_w11.py", self.root, COMMIT, self.digest],
                              capture_output=True, text=True)

    def rejected(self):
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("PASS W11", result.stdout)

    def test_complete(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("20 isolated runs", result.stdout)

    def test_regressions(self):
        good = self.log.read_text()
        for old, new in (("deleted 600 remaining 0", "deleted 340 remaining 260"),
                         ("scan deleted 600 remaining 0\n", ""),
                         ("seconds 15.02", "seconds 9.9"),
                         ("seconds 15.02", "seconds nan"),
                         ("slow PUT seconds 15.02\n", ""),
                         ("PASS namespace conflict identifies key\n", ""),
                         ("PASS streaming delete and slow conditional PUT\n", ""),
                         ("PASS cleanup ", "FAIL cleanup "),
                         ("rustfs-fuse " + VERSION, "rustfs-fuse 0.0.1"),
                         (NAME + ".tar.gz: OK", NAME + ".tar.gz: FAILED")):
            with self.subTest(new=new, old=old):
                self.assertIn(old, good)
                self.log.write_text(good.replace(old, new))
                self.rejected()

    def test_missing_lane_or_round(self):
        shutil.rmtree(self.root / "regression/2")
        self.rejected()
        shutil.rmtree(self.root / "regression")
        self.rejected()

    def test_reused_run(self):
        shutil.copy(self.root / "regression/1/results/N1.log", self.log)
        self.rejected()

    def test_other_version(self):
        shutil.rmtree(self.root / "package")
        info, self.digest = package(self.root / "package", "0.0.1")
        for path in self.root.glob("*/[12]/BUILDINFO"):
            path.write_bytes(info)
        for path in self.root.glob("*/[12]/pass.txt"):
            words = path.read_text().split()
            words[5] = self.digest
            path.write_text(" ".join(words) + "\n")
        self.rejected()


class Pinning(unittest.TestCase):
    def test_no_fixed_candidate_version(self):
        for name in ("w10.sh", "w11.sh", "check_w11.py", "check_regression.py", "package.sh", "package.py"):
            self.assertIsNone(re.search(r"\d+\.\d+\.\d+-alpha\.\d", (LAB / name).read_text()), name)


if __name__ == "__main__":
    unittest.main()
