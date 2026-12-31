# v0.2.0-alpha.3 readiness · 2026-12-29 UTC

[中文](alpha.3-readiness.zh-CN.md) · [Approved scope](v0.2.0-alpha.3.en.md) · [main CI](https://github.com/dalexhu/rustfs-fuse/actions/runs/52436862620)

**Hold the release.** The current plan requires multi-host validation on physical servers or on VMs across separate physical hypervisors. No D2 hosts have been assigned. Independent hosted runners each running their own four-node cluster provide repeated single-host observations. They do not form a D2 cluster.

| Gate | Evidence | Decision |
|---|---|---|
| W12 | [Preflight and two local rehearsals](w12/README.md) | The preflight accepts physical servers or VMs on five different hypervisors. Await allocation, dedicated volumes and approved operations |
| W13–14 | No D2 run | Blocked on W12. Verify cross-endpoint conditions and visibility before editing, quorum loss, rejoin and reconciliation |
| W15 | [Published alpha.2 controls](w15/README.md) | Available for comparison |
| W16 | [Journal, directory and PUT timing](w16/barrier.en.md) | Original three within budget on replay. Barrier 44/48, buffered 43/48. Keep lab-only |
| W17 | [Batched reads and orphan cleanup](w17/bulk.en.md) | 6/6 edit budgets and 72/72 native faults passed. D1 CPU fell but combined traffic exceeded PUT by about 8%. Recheck direct fsync tails |
| Review fixes | [ARM64 regression tests](write-regression.en.md) · [Native coverage](w16/paired.en.md) | N1 x86_64 regression passed on a timing build. Recheck on the candidate |
| W18 | No single release archive passed complete acceptance | Blocked |

## Conditions for reconsideration

1. Record D2 placement, trusted TLS, backends and quorum. Repeat setup and cleanup twice. Complete W13's 360 races per round and W14's editor, failure and recovery matrix. Any lost confirmed write, overwritten conflict, partial object, unrecoverable draft, automatic replay or failure to converge within 300 seconds blocks release.
2. Decide which paths to ship. The truncation path already runs in experimental write mode. The new barrier scheduling requires lab-timing. Multipart requires lab-multipart and an isolated lab endpoint. Keep both experiments out of regular builds pending qualification. Verify the selected implementation across all sizes including 64 MiB, permissions, power interruption, conflict, offline export and traffic. Recheck server costs on persistent physical volumes and exercise orphan cleanup on the final strategy. [Earlier server profiling](server/sweep.en.md) measured a different range layout.
3. Build once from a clean candidate commit. Record BUILDINFO, archive and binary hashes. Reuse those exact bytes for two complete consecutive N1, D1 and D2 acceptance rounds after the review fixes. Include ordinary CI, native checks, fault injection, cleanup, [stable read-only rollback](https://github.com/dalexhu/rustfs-fuse/releases/tag/v0.1.0) and [alpha.2 controls](v0.2.0-alpha.2-release.en.md). Repeat affected tests and acceptance after any correctness change.

This assessment authorizes no publication. A narrower single-host release would require a separate scope decision. Post-publication download checks remain a separate report.
