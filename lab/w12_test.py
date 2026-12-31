"""W12 synthetic negative cases. No Docker, external connections or real host IDs."""
import copy
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import w12
import w12_check as verify


def fixture(placement="physical"):
    data = w12.template()
    data.update(environment="isolated-lab", placement=placement, ca_sha256=w12.digest(b"test CA"))
    data["approved"].update(preflight=True, setup=True, cleanup=True)
    for index, (role, host) in enumerate(data["hosts"].items(), 1):
        host.update(asset="test-" + role, dedicated=True,
                    machine_sha256=w12.digest(role.encode()),
                    mount="/lab", fs_uuid=f"00000000-0000-0000-0000-{index:012d}",
                    tls_dns=f"node{index}.invalid")
        if placement == "vm":
            host.update(hypervisor="hyper-" + role, pinned=True, local_storage=True)
    return data


def snapshot(data, role, now):
    h = data["hosts"][role]
    return dict(role=role, binding=w12.inventory(data), machine_sha256=h["machine_sha256"],
                fs_uuid=h["fs_uuid"], time=now, virt="kvm" if data["placement"] == "vm" else "none", kernel="synthetic", arch="x86_64",
                cpu=4, fuse=role == "E", free=3 * 1024**3, empty=True, offset_ms=1.5,
                tls_ms={r: 1.0 for r in w12.ROLES if r != role})


def outcome(data, end):
    result = verify.blank(data)
    result.update(completed=end, preflight_passed=True, tls_verified=True, host_preserved=True,
                  proxy_retries=0, sets=[4], parity=2, ownership_verified=True, drafts_accounted=True)
    for r, node in result["nodes"].items():
        node.update(online=True, fs_uuid=data["hosts"][r]["fs_uuid"])
    for role, marker in result["markers"].items():
        marker["sha256"] = w12.digest(role.encode())
        for route, read in marker["reads"].items():
            read.update(sha256=marker["sha256"],
                        backend=route if route != "proxy" else role if role != "proxy" else "A")
    result["placement_after"] = {r: h["hypervisor"] for r, h in data["hosts"].items()}
    result["remaining"] = dict.fromkeys(result["remaining"], 0)
    return result


def save(path, obj):
    path.write_text(json.dumps(obj))


class W12(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = fixture()

    def test_template_is_blocked_without_contact(self):
        with patch("w12.socket.create_connection") as connect:
            with self.assertRaises(ValueError):
                w12.probe(w12.template(), "E", self.root)
            connect.assert_not_called()

    def test_invalid_scope_and_placement(self):
        for key in ("asset", "machine_sha256", "fs_uuid", "tls_dns"):
            data = fixture()
            data["hosts"]["D"][key] = data["hosts"]["C"][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                w12.inventory(data)
        for key in ("setup", "cleanup", "preflight"):
            data = fixture()
            data["approved"][key] = False
            with self.subTest(key=key), self.assertRaises(ValueError):
                w12.plan(data, self.root)
        self.data["environment"] = "production"
        with self.assertRaises(ValueError):
            w12.inventory(self.data)

    def test_vm_placement(self):
        good = fixture("vm")
        w12.inventory(good)
        for role in "DE":
            for value in ("hyper-A", "HYPER-A", "", "bad name"):
                data = fixture("vm")
                data["hosts"][role]["hypervisor"] = value
                with self.subTest(role=role, value=value), self.assertRaises(w12.Blocked):
                    w12.inventory(data)
        for field in ("pinned", "local_storage", "dedicated"):
            data = fixture("vm")
            data["hosts"]["B"][field] = False
            with self.subTest(field=field), self.assertRaises(w12.Blocked):
                w12.inventory(data)
        for value in ("unassigned", "container", "", None, []):
            with self.subTest(placement=value), self.assertRaises(w12.Blocked):
                w12.inventory({**good, "placement": value})
        # Neither mode accepts the other's records.
        with self.assertRaises(w12.Blocked):
            w12.inventory({**good, "placement": "physical"})
        with self.assertRaises(w12.Blocked):
            w12.inventory({**fixture(), "placement": "vm"})

    def test_vm_snapshots(self):
        data = fixture("vm")
        for kind in ("kvm", "vmware"):
            w12.check_snapshot(data, "E", {**snapshot(data, "E", 2000), "virt": kind}, 2000)
        for kind in ("none", "qemu", "lxc", "docker", "wsl", ""):
            with self.subTest(kind=kind), self.assertRaises(w12.Blocked):
                w12.check_snapshot(data, "E", {**snapshot(data, "E", 2000), "virt": kind}, 2000)

    def test_private_errors_redacted_and_duplicate_fields_rejected(self):
        path = self.root / "private-id.json"
        path.write_text('{"secret-example":1,"secret-example":2}')
        with self.assertRaises(ValueError):
            w12.load(path)
        rc = subprocess.run([sys.executable, "-B", w12.__file__, "plan", str(path),
                             str(self.root)], capture_output=True, text=True)
        self.assertNotEqual(rc.returncode, 0)
        self.assertFalse(rc.stdout)
        self.assertNotIn("secret-example", rc.stderr)
        self.assertNotIn("private-id", rc.stderr)

    def test_snapshot_checks(self):
        for field, value in (("virt", "kvm"), ("arch", "aarch64"), ("cpu", 0), ("free", 1),
                             ("empty", False), ("fs_uuid", "wrong"), ("fuse", False),
                             ("time", 0), ("offset_ms", -101), ("tls_ms", {}),
                             ("machine_sha256", "wrong"), ("binding", "wrong")):
            snap = snapshot(self.data, "E", 2000)
            snap[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                w12.check_snapshot(self.data, "E", snap, 2000)

    def test_probe_client_with_stubbed_linux_and_tls(self):
        for placement, code, kind in (("physical", 1, "none"), ("vm", 0, "kvm"),
                                      ("vm", 0, "vmware")):
            with self.subTest(kind=kind):
                self.data = fixture(placement)
                self.assertEqual(self.run_probe(code, kind)["virt"], kind)
        for placement, code, kind in (("physical", 0, "kvm"), ("physical", 0, "none"),
                                      ("vm", 1, "none"), ("vm", 1, "kvm"), ("vm", 0, "lxc"),
                                      ("vm", 0, "qemu"), ("vm", 1, "")):
            with self.subTest(placement=placement, code=code, kind=kind):
                self.data = fixture(placement)
                with self.assertRaisesRegex(w12.Blocked, "virtualization does not match"):
                    self.run_probe(code, kind)

    def run_probe(self, code, kind):
        # Feed stat and clock observations through the same parser as a Linux client.
        host = self.data["hosts"]["E"]
        root = Mock()
        root.as_posix.return_value = "/lab"
        root.resolve.return_value = root
        root.is_mount.return_value = True
        root.stat.return_value.st_dev = 7
        root.iterdir.return_value = iter([])
        system = Mock()
        system.stat.return_value.st_dev = 1
        machine = Mock()
        machine.read_bytes.return_value = b"E"
        ca = Mock()
        ca.read_bytes.return_value = b"test CA"
        virt = Mock(returncode=code, stdout=kind + "\n")
        tracking = "Stratum : 3\nSystem time : 0.003 seconds slow of NTP time\nLeap status : Normal"
        with (patch("w12.platform.system", return_value="Linux"),
              patch("w12.platform.machine", return_value="x86_64"),
              patch("w12.Path", side_effect={"/": system, "/etc/machine-id": machine,
                                             "/lab": root}.__getitem__),
              patch("w12.subprocess.run", return_value=virt),
              patch("w12.command", side_effect=[host["fs_uuid"], "rw,noatime", "/dev/x", tracking]),
              patch("w12.os.stat", return_value=Mock(st_mode=stat.S_IFCHR)),
              patch("w12.os.access", return_value=True),
              patch("w12.os.getuid", return_value=1000),
              patch("w12.shutil.which", return_value="/bin/fusermount3"),
              patch("w12.shutil.disk_usage", return_value=Mock(free=3 * 1024**3)),
              patch("w12.ssl.create_default_context") as context,
              patch("w12.socket.create_connection") as connect):
            snap = w12.probe(self.data, "E", ca)
            self.assertEqual(snap["offset_ms"], 3)
            self.assertEqual(connect.call_count, 4)
            self.assertEqual(context.return_value.wrap_socket.call_count, 4)
        return snap

    def test_two_offline_cycles(self):
        for placement, scope in (("physical", "D2_OPERATOR_RECORDS_ONLY"),
                                 ("vm", "D2_VM_OPERATOR_RECORDS_ONLY")):
            with self.subTest(placement=placement):
                self.two_cycles(placement, scope)

    def two_cycles(self, placement, scope):
        folders = []
        for i in range(2):
            directory = self.root / placement / str(i)
            directory.mkdir(parents=True)
            folders.append(directory)
            data = fixture(placement)
            now = 100 * (i + 1)
            save(directory / "inventory.json", data)
            for role in w12.ROLES:
                save(directory / (role + ".json"), snapshot(data, role, now))
            save(directory / "plan.json", w12.plan(data, directory, now))
            save(directory / "outcome.json", outcome(data, now + 1))
        summary = verify.check("d2", folders)
        self.assertEqual(summary["scope"], scope)
        self.assertNotIn("hyper-", json.dumps(summary))
        self.assertNotIn(".invalid", json.dumps(summary))
        self.assertNotIn("machine_sha256", json.dumps(summary))
        with self.assertRaises(ValueError):
            verify.check("d2", folders[::-1])
        (folders[0] / "A.json").unlink()
        with self.assertRaises(FileNotFoundError):
            verify.check("d2", folders)

    def test_vm_moved_or_unchecked(self):
        data = fixture("vm")
        good = outcome(data, 101)
        verify.d2(data, good)
        for after in (dict.fromkeys(w12.ROLES), {}, {**good["placement_after"], "D": "hyper-A"},
                      {**good["placement_after"], "E": "spare"}):
            with self.subTest(after=after), self.assertRaises(w12.Blocked):
                verify.d2(data, {**good, "placement_after": after})

    def test_invalid_cycle(self):
        good = outcome(self.data, 101)
        for field, value in (("proxy_retries", 1), ("sets", [16]), ("parity", 1),
                             ("host_preserved", False), ("tls_verified", False),
                             ("preflight_passed", False), ("ownership_verified", False),
                             ("drafts_accounted", False), ("nodes", {}), ("markers", {}),
                             ("run", "wrong"), ("image", "wrong"), ("binding", "wrong")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify.d2(self.data, {**good, field: value})
        for resource in good["remaining"]:
            bad = copy.deepcopy(good)
            bad["remaining"][resource] = 1
            with self.subTest(resource=resource), self.assertRaises(ValueError):
                verify.d2(self.data, bad)
        for field, value in (("sha256", "stale"), ("backend", "C")):
            bad = copy.deepcopy(good)
            bad["markers"]["A"]["reads"]["B"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify.d2(self.data, bad)
        for marker in good["markers"].values():
            marker["reads"]["proxy"]["backend"] = "A"
        with self.assertRaises(ValueError):
            verify.d2(self.data, good)


if __name__ == "__main__":
    unittest.main()
