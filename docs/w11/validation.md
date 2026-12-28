# W11 · v0.2.0-alpha.2 candidate acceptance

[简体中文](validation.zh-CN.md) · [Testing and rollback](README.md) · [Linux CI](https://github.com/dalexhu/rustfs-fuse/actions/runs/52393160923) · [Native acceptance](https://github.com/dalexhu/rustfs-fuse/actions/runs/52393160881)

On 2026-12-28 UTC both N1 and D1 passed twice. The package is ready for prerelease review. D2 across hosts is untested. This report covers the candidate only. Keep v0.1.0 as the stable read-only release. Client sources match alpha.1. Writes require explicit opt-in. Use one mount and one writer on a disposable unversioned bucket with plain objects up to 64 MiB.

## Results

[Environment, hashes and run IDs](evidence.txt) identify a single archive built from a clean commit. Linux CI passed 38 tests. Native acceptance passed on attempt one. Three separate GitHub-hosted Ubuntu 24.04 x86_64 VMs ran two consecutive rounds per lane with pinned RustFS 1.1.0 and proxy images and separately built test workers. All 18 isolated environments confirmed cleanup.

- Round durations were 107 and 103 seconds for writes, 97 and 94 for faults, 184 and 181 for benchmarks.
- Standalone N1, D1 fixed A and D1 proxy produced 35, 36 and 36 PASS lines per round. Both proxy runs wrote through all four backends. Each of six mount suites ran 128 random writes with seed 42 and four byte comparisons, Vim saves, conflicts, draft export, revocation, v0.1.0 rollback and read-only write rejection.
- D1 ran four processes on one host, with four memory drives per process for ordinary testing or one retained volume per process for faults. Two rounds of 360 conditional races per layout yielded 1,440 races, each with one HTTP 200 and one 412. The first HEAD and GET on each node matched the winner. [S3 reproducer](../w08/README.md)
- Nine fault scenarios ran six times each. All six writes committed with three nodes live. With two live, all six returned EIO without committing. All six lost replies produced EIO despite a remote commit. All 42 records tracking recovery replay reported zero. Check remote data and export drafts before retrying.
- One benchmark VM collected 540 measured samples and 54 warmups. Editing one byte of a 64 MiB object transferred 128 MiB of object data. Round one and two fsync p95 values in ms were 420.67 and 422.29 on N1, 516.40 and 469.66 on A, 478.20 and 475.22 via proxy. Compare only within this VM.

## Independent verification

After downloading all four Actions artifacts we [rechecked](README.md) hashes, BUILDINFO, ELF, logs and individual records. The validator rejected a corrupt archive, changed source identity, mixed run IDs, a missing race, a duplicate sample and missing cleanup. An additional local amd64 emulation run on ARM64 passed 15 mount checks and offline draft export. We verified 187 dependency notice sets and bilingual documentation. Local timings are excluded.

Actions warned that the v4 artifact actions were automatically moved from Node 20 to 24. They passed and can be upgraded separately. Reuse the original archive, check the tag commit and repeat verification using published mode after downloading from the release. Record that result separately.
