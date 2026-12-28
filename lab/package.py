"""Build a Linux x86_64 candidate from an exported commit, never publish it."""

import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib


def cargo(*args):
    return subprocess.check_output(["cargo", *args], text=True)


source, output = sys.argv[1:]
kind = "tree" if source.startswith("tree:") else "commit"
commit = source.removeprefix("tree:")
if not re.fullmatch(r"[0-9a-f]{40}", commit):
    sys.exit("expected full source identifier")
target = "x86_64-unknown-linux-gnu"
version = tomllib.loads(Path("Cargo.toml").read_text())["package"]["version"]
name = f"rustfs-fuse-v{version}-linux-x86_64"
metadata = json.loads(cargo("metadata", "--locked", "--filter-platform", target,
                            "--format-version=1"))
deps = set(cargo("tree", "--locked", "--target", target, "-e", "normal,build",
                 "--prefix", "none", "-f", "{p}").splitlines())
deps = {line.split(" (")[0] for line in deps}
deps.remove(f"rustfs-fuse v{version}")
cargo("build", "--release", "--locked", "--target", target, "--bin", "rustfs-fuse")
binary = Path(metadata["target_directory"]) / target / "release/rustfs-fuse"
with binary.open("rb") as f:
    header = f.read(20)
if header[:6] != b"\x7fELF\x02\x01" or header[18:] != b"\x3e\x00":
    sys.exit("wrong executable architecture")
out = Path(output)
out.mkdir()
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "BUILDINFO").write_text(
        f"version={version}\n{kind}={commit}\ntarget={target}\n" +
        subprocess.check_output(["rustc", "-Vv"], text=True)
    )
    files = {p: Path(p) for p in ["README.md", "LICENSE", "CHANGELOG.md"]}
    files.update({"rustfs-fuse": binary, "BUILDINFO": root / "BUILDINFO"})
    for doc in ("docs/w05/README.md", "docs/w05/summary.md", "docs/w05/raw.jsonl", "docs/w04/README.md", "docs/w02-w03/README.md"):
        files[doc] = Path(doc)
    for directory in range(6, 12):
        for doc in Path(f"docs/w{directory:02}").iterdir():
            if doc.is_file():
                files[str(doc)] = doc
    for doc in Path("docs").glob("v0.2.0-alpha.*.md"):
        files[str(doc)] = doc
    inventory = []
    for pkg in metadata["packages"]:
        key = f"{pkg['name']} v{pkg['version']}"
        if key not in deps:
            continue
        deps.remove(key)
        inventory.append(f"{key}\t{pkg['license']}\t{pkg['repository']}")
        src = Path(pkg["manifest_path"]).parent
        notices = [p for p in src.iterdir() if p.is_file() and
                   p.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "COPYRIGHT"))]
        if pkg["name"] == "aws-lc-sys":
            notices.append(src / "aws-lc/LICENSE")
        if key in ("vsimd v0.8.0", "base64-simd v0.8.0"):
            # Nugine/simd at d74c030d9dc4f3cae02146d1f497ff62726ef09a
            notices.append(Path("lab/simd.LICENSE"))
        if not notices:
            sys.exit(f"missing notices for {key}")
        for path in notices:
            files[f"licenses/{key.replace(' ', '-')}/{path.parent.name}-{path.name}"] = path
    if deps:
        sys.exit(f"missing metadata for {deps}")
    files["THIRD_PARTY.txt"] = root / "THIRD_PARTY.txt"
    files["THIRD_PARTY.txt"].write_text("\n".join(sorted(inventory)) + "\n")
    archive = out / (name + ".tar.gz")
    with archive.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for rel, path in sorted(files.items()):
                item = tarfile.TarInfo(f"{name}/{rel}")
                item.mode = 0o755 if rel == "rustfs-fuse" else 0o644
                item.size = path.stat().st_size
                with path.open("rb") as f:
                    tar.addfile(item, f)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (out / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")
    print(commit, digest, archive.name)
