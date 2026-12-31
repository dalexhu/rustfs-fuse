"""Check W12 rehearsals offline. Print only run IDs, aliases and bounded metrics."""
import argparse
import json
from pathlib import Path
import re
import sys
import time

from w12 import Blocked, IMAGE, ROLES, STORAGE, inventory, load, plan, require, unique

ROUTES = list(STORAGE) + ["proxy"]


def d1(log):
    first, body = log.split("\n", 1)
    require(re.fullmatch("lab=volumes rff-[a-f0-9]{16}", first), "invalid volume run")
    run = first.split()[1]
    info, end = json.JSONDecoder(object_pairs_hook=unique).raw_decode(body)
    servers, backend = info["servers"], info["backend"]
    require(backend["backendType"] == "Erasure" and backend["onlineDisks"] == 4 and
            backend["offlineDisks"] == 0 and backend["totalSets"] == [1] and
            backend["totalDrivesPerSet"] == [4] and backend["standardSCParity"] == 2,
            "unexpected storage topology")
    require(sorted(s["endpoint"] for s in servers) == [f"node{i}:9000" for i in range(1, 5)]
            and all(s["state"] == "online" and s["drives"] == 1 for s in servers)
            and len({s["version"] for s in servers}) == 1, "unexpected nodes")
    lines = body[end:].strip().splitlines()
    require(len(lines) == 12 and lines[:5] == [f"PASS writer={i} reads=5" for i in range(1, 6)]
            and lines[5] == "PASS writer=B reader=C mount=proxy", "incomplete marker matrix")
    fixed = [line.split() for line in lines[6:10]]
    require(sorted(port for port, dest in fixed) == ["9101", "9102", "9103", "9104"] and
            len({dest for port, dest in fixed}) == 4, "invalid direct routes")
    require(re.fullmatch("PASS direct=4 proxy_backends=[2-4]", lines[10]), "no rotation")
    require(lines[11] == "PASS cleanup " + run, "missing cleanup")
    return dict(run=run, marker_reads=25, drives=4, sets=1, parity=2,
                proxy_backends=int(lines[10][-1]), cleanup=True)


def d2(data, outcome):
    # Machine identities stay private. Bind operator evidence to all inventory fields.
    require(inventory(data) == outcome["binding"] and data["run"] == outcome["run"],
            "wrong inventory")
    require(all(data["approved"][scope] for scope in ("setup", "cleanup")),
            "missing lifecycle scope")
    require(outcome["image"] == IMAGE and outcome["preflight_passed"] is True,
            "wrong image or missing preflight")
    require(outcome["tls_verified"] is True and outcome["host_preserved"] is True and
            type(outcome["proxy_retries"]) is int and outcome["proxy_retries"] == 0, "unsafe routes")
    nodes = outcome["nodes"]
    require(set(nodes) == set(STORAGE) and all(nodes[r]["online"] is True and
            nodes[r]["fs_uuid"] == data["hosts"][r]["fs_uuid"] for r in STORAGE),
            "unexpected placement")
    # Observed again after cleanup. A guest that moved could have shared a failure domain.
    require(outcome["placement_after"] == {r: data["hosts"][r]["hypervisor"] for r in ROLES},
            "placement changed or not rechecked")
    require(outcome["sets"] == [4] and outcome["parity"] == 2, "unexpected layout")
    markers = outcome["markers"]
    require(set(markers) == set(ROUTES) and len({m["sha256"] for m in markers.values()}) == 5,
            "independent markers required")
    backends = set()
    for writer in ROUTES:
        marker = markers[writer]
        require(re.fullmatch("[0-9a-f]{64}", marker["sha256"]), "invalid marker")
        require(set(marker["reads"]) == set(ROUTES), "incomplete read set")
        for route, response in marker["reads"].items():
            require(response["sha256"] == marker["sha256"], "stale marker")
            backend = response["backend"]
            if route == "proxy":
                require(backend in list(STORAGE), "unknown proxy backend")
                backends.add(backend)
            else:
                require(backend == route, "misrouted read")
    require(len(backends) >= 2, "no rotation")
    require(outcome["ownership_verified"] is True and outcome["drafts_accounted"] is True,
            "unverified cleanup")
    remaining = outcome["remaining"]
    require(set(remaining) == {"buckets", "uploads", "identities", "processes", "mounts"} and
            all(type(n) is int and n == 0 for n in remaining.values()), "residue")
    return dict(run=data["run"], marker_reads=25, drives=4, sets=1, parity=2,
                proxy_backends=len(backends), cleanup=True)


def blank(data):
    return dict(binding=inventory(data), run=data["run"], image=IMAGE, preflight_passed=False,
                completed=0, tls_verified=False, host_preserved=False, proxy_retries=None,
                nodes={r: dict(online=False, fs_uuid="") for r in STORAGE},
                placement_after=dict.fromkeys(ROLES), sets=[], parity=None,
                markers={r: dict(sha256="", reads={s: dict(sha256="", backend="") for s in ROUTES})
                         for r in ROUTES}, ownership_verified=False, drafts_accounted=False,
                remaining=dict.fromkeys(("buckets", "uploads", "identities", "processes", "mounts")))


def check(mode, files):
    if mode == "blank":
        require(len(files) == 1, "supply a single inventory")
        return blank(load(files[0]))
    require(len(files) == 2, "supply two cycles")
    if mode == "d1":
        rounds = [d1(p.read_text()) for p in files]
        scope = "D1_CONTROL_ONLY"
    else:
        inventories = [load(folder / "inventory.json") for folder in files]
        require(all(inventories[0][k] == inventories[1][k] for k in ("hosts", "placement")),
                "mixed hosts")
        rounds = []
        previous = 0
        for data, folder in zip(inventories, files):
            issued = load(folder / "plan.json")
            require(issued == plan(data, folder, issued["issued"]), "missing preflight evidence")
            outcome = load(folder / "outcome.json")
            require(previous < issued["issued"] < outcome["completed"] <= time.time(),
                    "overlapping cycles")
            rounds.append(d2(data, outcome))
            previous = outcome["completed"]
        scope = ("D2_VM_OPERATOR_RECORDS_ONLY" if inventories[0]["placement"] == "vm"
                 else "D2_OPERATOR_RECORDS_ONLY")
    require(len({r["run"] for r in rounds}) == 2, "duplicate run")
    return dict(scope=scope, image=IMAGE, rounds=rounds, quorum="not inferred")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=["d1", "d2", "blank"])
    cli.add_argument("files", nargs="+", type=Path)
    args = cli.parse_args()
    try:
        print(json.dumps(check(args.mode, args.files), indent=2))
    except Blocked as error:
        sys.exit(f"BLOCKED W12: {error}")
    except Exception:
        sys.exit("BLOCKED W12: review both private rehearsal records")
