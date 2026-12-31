# W12 · Multi-host preflight and rehearsal

[简体中文](README.zh-CN.md) · [Alpha.3 plan](../v0.2.0-alpha.3.en.md) · [Local evidence](local.json)

**D2 is pending host allocation.** On 2026-12-28 UTC we exercised the inventory, evidence checks and two D1 deployments on one local ARM64 Docker daemon. No dedicated host was contacted, no physical outage was injected and no D2 write result is claimed. Keep W13 and W14 blocked until an operator verifies D2.

| Check | Result |
| --- | --- |
| Offline Python tests | Ten pass, including both placements, guests sharing or changing hypervisors, synthetic Linux and TLS observations, replayed inventories, invalid scopes, stale clocks, wrong disks, missing records, incomplete cleanup and redaction |
| D1, RustFS 1.1.0 | Two fresh clusters. Each reported four online nodes in one four-drive erasure set with standard parity 2 |
| Routes per cycle | Five marker writes, 25 matching reads, four distinct direct backends and four observed proxy backends. The emulated amd64 SDK probe wrote via B and read via C and the proxy |
| Cleanup | Both cycles reported cleanup. An independent check found zero Docker containers, volumes and networks with either run label |
| Rejection checks | Reusing a log, removing its cleanup line, reducing the proxy to one backend or using the unassigned template all failed |

## Local D1 control

Use Python 3.11+ and the [W07 prerequisites](../w07/README.md) on a disposable local Docker host. Verify the active Docker context first. [cluster.sh](../../lab/cluster.sh) allocates random credentials, networks and container volumes and removes its labeled resources. The controller checks direct and proxy routes over loopback. Raw logs can contain private addresses. Keep them under ignored dist and publish only the filtered summary.

```bash
set -euo pipefail
umask 077
python3 -B lab/w12_test.py -v
mkdir -p dist
work=$(mktemp -d "$PWD/dist/w12.XXXXXXXX")
for n in 1 2; do
  bash lab/cluster.sh volumes >"$work/cycle$n.log" 2>"$work/cycle$n.err"
done
python3 -B lab/w12_check.py d1 "$work/cycle1.log" "$work/cycle2.log"
```

## Placement

| `placement` | Hosts A–E | What a pass supports |
| --- | --- | --- |
| `physical` | Five separate physical machines | Multi-host behavior on physical servers |
| `vm` | Five KVM or VMware guests, each on a different physical hypervisor | Multi-host behavior on VMs across physical hypervisors. The summary scope is `D2_VM_OPERATOR_RECORDS_ONLY` |

With `vm`, dedicated means the guest and its lab volume. The hypervisor may run other workloads. A guest cannot see which hypervisor runs it, so an operator must read the mapping from the hypervisors. Force-stopping a guest does not test physical power loss, because the hypervisor and disk controller caches survive. Shared hypervisors also make latency unsuitable for the 10% gate.

## Private D2 inventory

[Preflight tool](../../lab/w12.py) · [Offline validator](../../lab/w12_check.py) · [Tests](../../lab/w12_test.py)

The D2 commands below are for assigned test hosts only. No SSH, disk initialization, bucket creation, process control or fault injection is implemented by these tools. Operators approve and perform lifecycle actions separately. Inventory flags record approvals and cannot grant them. Keep all files private, outside the lab volumes. Never add credentials. Use a fresh directory and run ID for each cycle.

```bash
set -euo pipefail
umask 077
mkdir -p dist
cycle=$(mktemp -d "$PWD/dist/w12-private.XXXXXXXX")
python3 -B lab/w12.py template >"$cycle/inventory.json"
```

1. Verify assets against the authorized host inventory. Require four separate dedicated Linux hosts A–D and an independent x86_64 Linux client E, all matching one `placement`. Record the physical mapping privately. Local virtualization checks and unique IDs alone cannot prove physical separation. Set `environment` to `isolated-lab` after review. Record actual permissions for preflight, setup, cleanup and faults. Leave fault permission false unless separately authorized.
2. Set each `asset` to a unique asset reference, `dedicated` to true only after checking ownership, and `machine_sha256` to the first field of `sha256sum /etc/machine-id` on that machine. Supply an absolute mount root and its matching lowercase filesystem UUID from `findmnt -nro UUID --mountpoint "$mount"`. Use separate empty local read/write filesystems with at least 2 GiB free, including scratch space on E. An unexpected entry blocks the check. Never remove existing data to satisfy it.
   - For `vm`, set `hypervisor` to a private alias, different for all five guests. Set `pinned` to true only after disabling live migration, automatic failover and scheduled moves for the guest. Set `local_storage` to true only if its virtual disks are on storage local to that hypervisor, not NFS, SAN or a replicated pool. Regenerate the machine ID and filesystem UUID of cloned guests.
   - For `physical`, leave `hypervisor` empty and both flags false.
3. Supply approved pre-existing `tls_dns` and `tls_port` listeners, one per host, and pin the SHA-256 of the private lab CA certificate bundle in PEM format as `ca_sha256`. Each host contacts only its four declared peers for TLS handshakes, without sending an S3 request. The 5 s budget includes DNS, connection and handshake. This tests trust and connectivity to those listeners. Verify actual S3 and inter-node TLS separately at deployment.
4. Distribute the same approved inventory and CA through the lab's private channel. Run the probe locally on each machine with its own role. Require systemd-detect-virt to report none for `physical`, or kvm or vmware for `vm`. Containers and software emulation are rejected. Also require findmnt, synchronized chrony with [system clock correction](https://chrony-project.org/doc/4.7/chronyc.html) within 100 ms, and on E a non-root user with access to /dev/fuse and fusermount3. These time and capacity limits are proposed lab gates. The probe records kernel, architecture, CPUs, free bytes and peer timings. Copy the five private snapshots back to the cycle directory.

```bash
# On each host set cycle, role (A through E) and ca to approved local values.
python3 -B lab/w12.py probe "$cycle/inventory.json" "$role" "$ca" >"$cycle/$role.json"
# On the coordinator after all five snapshots arrive.
python3 -B lab/w12.py plan "$cycle/inventory.json" "$cycle" >"$cycle/plan.json"
python3 -B lab/w12_check.py blank "$cycle/inventory.json" >"$cycle/outcome.json"
```

## Deployment and cleanup checklist

The plan requires both setup and cleanup approval and five matching snapshots no more than 30 minutes old. A changed inventory requires fresh observations. Recheck ownership immediately before any action. Preserve original private evidence alongside the generated blank outcome.

1. Confirm each empty device again and use the pinned RustFS image on one volume per storage node. Verify TLS, one common cluster, four online nodes, one set of four drives and parity 2 from admin observations. Record actual per-node UUIDs, image, placement and `sets` as `[4]`. Do not infer write quorum from parity. Measure quorum under the separate W14 fault scope.
2. Use the generated run ID as the disposable bucket and resource label. Create fresh identities scoped to this bucket. Keep administration separate from marker writes and independent reads. Preserve the signed Host and disable proxy retries. Validate four direct paths and rotation via E. Write a different marker through each of A, B, C, D and proxy. Enter the expected SHA-256 and the first full read digest and observed backend through all five routes per marker. Require at least two proxy backends. Keep payloads, TLS details and raw access logs private.
3. Stop on ambiguity. Account for drafts, export and verify exceptional data before cleanup. Unmount, abort owned incomplete uploads, remove only owned objects and bucket, revoke test identities, stop owned processes and inspect remaining counts. Never wipe devices automatically. Record zero only after independent checks. Read the guest-to-hypervisor mapping again and enter it as `placement_after`, or an empty string per role for `physical`. A changed or missing mapping invalidates the cycle. Record completion as UTC Unix seconds. Repeat with a new run ID on the same approved assets after independent empty-volume confirmation.
4. Run the following command on the coordinator. It checks recorded facts, chronology and inventory bindings. It cannot authenticate manual observations or authorize W13 by itself. Only the bounded summary may be considered for publication after review.

```bash
python3 -B lab/w12_check.py d2 "$first_cycle" "$second_cycle"
```
