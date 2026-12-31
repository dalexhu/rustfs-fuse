"""W12. Local, read-only D2 preflight and offline evidence checks. No SSH."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import time

STORAGE = "ABCD"
ROLES = STORAGE + "E"
# Full virtualization only. Containers and software emulation are rejected.
VIRT = {"physical": ("none",), "vm": ("kvm", "vmware")}
IMAGE = "rustfs/rustfs@sha256:2b7ab5b97481d4670de29826b09999ec809ad94e1825cec39642023477742620"


class Blocked(ValueError):
    """Safe to print. Only fixed field names and reasons."""


def require(ok, reason):
    if not ok:
        raise Blocked(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate field")
    return obj


def load(path):
    return json.loads(path.read_text(), object_pairs_hook=unique)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def template():
    return {
        "run": "rff-" + secrets.token_hex(8), "image": IMAGE, "environment": "unassigned",
        "placement": "unassigned",
        "approved": dict.fromkeys(("preflight", "setup", "cleanup", "faults"), False),
        "ca_sha256": "", "hosts": {
            role: {"asset": "", "machine_sha256": "", "dedicated": False, "mount": "",
                   "fs_uuid": "", "tls_dns": "", "tls_port": 443,
                   "hypervisor": "", "pinned": False, "local_storage": False}
            for role in ROLES},
    }


def inventory(data):
    schema = template()
    require(data.keys() == schema.keys() and data["image"] == IMAGE, "schema or image")
    require(data["environment"] == "isolated-lab", "not an isolated lab")
    require(data["placement"] in list(VIRT), "placement must be physical or vm")
    virtual = data["placement"] == "vm"
    require(re.fullmatch("rff-[0-9a-f]{16}", data["run"]), "run ID")
    approvals = data["approved"]
    require(approvals.keys() == schema["approved"].keys() and
            all(type(v) is bool for v in approvals.values()) and approvals["preflight"],
            "missing preflight scope")
    require(re.fullmatch("[0-9a-f]{64}", data["ca_sha256"]), "CA pin")
    hosts = data["hosts"]
    require(set(hosts) == set(ROLES), "expected A through E")
    for role, h in hosts.items():
        require(h.keys() == schema["hosts"][role].keys() and h["dedicated"] is True,
                "dedicated lab assets required")
        require(re.fullmatch("[A-Za-z0-9_-]{2,64}", h["asset"]), "asset mapping")
        require(re.fullmatch("[0-9a-f]{64}", h["machine_sha256"]), "machine binding")
        require(re.fullmatch("/[A-Za-z0-9/_-]+", h["mount"]) and
                Path(h["mount"]).as_posix() == h["mount"], "dedicated mount path")
        require(re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", h["fs_uuid"]),
                "filesystem UUID")
        require(re.fullmatch(r"([a-z0-9][a-z0-9-]*\.)+[a-z][a-z0-9-]*", h["tls_dns"]) and
                type(h["tls_port"]) is int and 1 <= h["tls_port"] <= 65535, "lab TLS peer")
        if virtual:
            require(re.fullmatch("[A-Za-z0-9_-]{2,64}", h["hypervisor"]), "hypervisor mapping")
            require(h["pinned"] is True, "guest may migrate between hypervisors")
            require(h["local_storage"] is True, "hypervisor-local storage required")
        else:
            require(h["hypervisor"] == "" and h["pinned"] is False and h["local_storage"] is False,
                    "physical inventory lists a hypervisor")
    distinct = ["asset", "machine_sha256", "fs_uuid", "tls_dns"]
    if virtual:
        distinct.append("hypervisor")
    for field in distinct:
        require(len({h[field].lower() for h in hosts.values()}) == len(ROLES),
                "duplicate " + field)
    return digest(json.dumps(data, sort_keys=True).encode())


def command(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL,
                                   timeout=10).strip()


def check_host(data, role, snap, now):
    h = data["hosts"][role]
    require(snap["role"] == role and snap["binding"] == inventory(data) and
            snap["machine_sha256"] == h["machine_sha256"] and snap["fs_uuid"] == h["fs_uuid"],
            "inventory, machine or disk mismatch")
    require(-1 <= now - snap["time"] <= 1800, "snapshot age")
    require(snap["kernel"] and snap["arch"] in ("x86_64", "aarch64") and
            type(snap["cpu"]) is int and snap["cpu"] > 0, "Linux host required")
    require(snap["virt"] in VIRT[data["placement"]], "virtualization does not match placement")
    require(role != "E" or (snap["arch"] == "x86_64" and snap["fuse"] is True),
            "native x86_64 FUSE client required")
    require(snap["empty"] is True and type(snap["free"]) is int and snap["free"] >= 2 * 1024**3,
            "empty lab mount with 2 GiB free required")
    require(type(snap["offset_ms"]) in (int, float) and abs(snap["offset_ms"]) <= 100, "clock offset")


def check_snapshot(data, role, snap, now):
    check_host(data, role, snap, now)
    peers = snap["tls_ms"]
    require(set(peers) == set(ROLES) - {role} and
            all(type(ms) in (int, float) and math.isfinite(ms) and 0 < ms <= 5000
                for ms in peers.values()), "TLS timings")


def probe(data, role, ca):
    binding = inventory(data)
    host = data["hosts"][role]
    require(platform.system() == "Linux", "Linux required")
    machine = digest(Path("/etc/machine-id").read_bytes())
    require(machine == host["machine_sha256"], "wrong host")
    virt = subprocess.run(["systemd-detect-virt"], text=True, capture_output=True, timeout=10)
    kind = virt.stdout.strip()
    # The command exits 1 only when it detects no virtualization.
    require(virt.returncode == (1 if kind == "none" else 0) and kind in VIRT[data["placement"]],
            "virtualization does not match placement")
    root = Path(host["mount"])
    require(root.resolve(strict=True) == root and root.is_mount(), "not a mount root")
    uuid = command("findmnt", "-nro", "UUID", "--mountpoint", str(root))
    require(uuid == host["fs_uuid"] and root.stat().st_dev != Path("/").stat().st_dev,
            "wrong lab device")
    require("rw" in command("findmnt", "-nro", "OPTIONS", "--mountpoint", str(root)).split(","),
            "read-only volume")
    require(not any(root.iterdir()), "lab filesystem is not empty")
    require(command("findmnt", "-nro", "SOURCE", "--mountpoint", str(root)).startswith("/dev/"),
            "local block device required")
    tracking = command("chronyc", "-n", "tracking")
    clock = dict(line.split(":", 1) for line in tracking.splitlines() if ":" in line)
    clock = {key.strip(): val.strip() for key, val in clock.items()}
    require(clock["Leap status"] == "Normal" and 0 < int(clock["Stratum"]) < 16,
            "unsynchronized clock")
    fuse = role == "E" and stat.S_ISCHR(os.stat("/dev/fuse").st_mode) and bool(
        shutil.which("fusermount3") and os.access("/dev/fuse", os.R_OK | os.W_OK) and os.getuid())
    snap = dict(role=role, binding=binding, machine_sha256=machine, fs_uuid=uuid,
                time=int(time.time()), virt=kind, kernel=platform.release(), arch=platform.machine(),
                cpu=os.cpu_count(), fuse=fuse, free=shutil.disk_usage(root).free,
                empty=True, offset_ms=float(clock["System time"].split()[0]) * 1000, tls_ms={})
    check_host(data, role, snap, time.time())
    pem = ca.read_bytes()
    require(digest(pem) == data["ca_sha256"], "CA mismatch")
    context = ssl.create_default_context(cadata=pem.decode("ascii"))
    for peer, target in data["hosts"].items():
        if peer == role:
            continue
        name = target["tls_dns"]
        start = time.monotonic()
        with socket.create_connection((name, target["tls_port"]), timeout=5) as raw:
            with context.wrap_socket(raw, server_hostname=name):
                snap["tls_ms"][peer] = (time.monotonic() - start) * 1000
    check_snapshot(data, role, snap, time.time())
    return snap


def plan(data, folder, now=None):
    binding = inventory(data)
    require(data["approved"]["setup"] and data["approved"]["cleanup"],
            "setup and cleanup must both be approved")
    if now is None:
        now = int(time.time())
    for role in ROLES:
        check_snapshot(data, role, load(folder / (role + ".json")), now)
    return dict(status="D2_PLAN_ONLY", run=data["run"], image=IMAGE, binding=binding, issued=now,
                placement=data["placement"],
                scope={"A-D": "one RustFS process and one verified empty volume each",
                       "E": "non-root FUSE, proxy and independent reader"},
                routes=["A", "B", "C", "D", "proxy"], bucket=data["run"],
                cleanup=["verify ownership", "preserve drafts", "unmount", "abort owned uploads",
                         "remove lab objects and bucket", "revoke lab identities",
                         "stop owned processes", "verify zero residue"],
                faults_in_scope=data["approved"]["faults"],
                fault_boundary="lab guests only, never hypervisors or shared networks"
                if data["placement"] == "vm" else "lab hosts only, never shared networks")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    modes.add_parser("template")
    for mode in ("probe", "plan"):
        parser = modes.add_parser(mode)
        parser.add_argument("inventory", type=Path)
        if mode == "probe":
            parser.add_argument("role", choices=list(ROLES))
            parser.add_argument("ca", type=Path)
        else:
            parser.add_argument("folder", type=Path)
    args = cli.parse_args()
    if args.mode == "template":
        return template()
    data = load(args.inventory)
    if args.mode == "probe":
        return probe(data, args.role, args.ca)
    return plan(data, args.folder)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2, allow_nan=False))
    except Blocked as error:
        sys.exit(f"BLOCKED W12: {error}")
    except Exception:
        # Paths, TLS errors and inventory fields can reveal private host information.
        sys.exit("BLOCKED W12: check private inventory, approvals and host prerequisites")
