"""The candidate version. Cargo.toml is the only place that sets it."""
from pathlib import Path
import re
import tomllib

VERSION = tomllib.loads((Path(__file__).resolve().parent.parent / "Cargo.toml").read_text())["package"]["version"]
if not re.fullmatch(r"\d+\.\d+\.\d+(-[a-z0-9.]+)?", VERSION):
    raise SystemExit("unexpected version " + VERSION)

if __name__ == "__main__":
    print(VERSION)
