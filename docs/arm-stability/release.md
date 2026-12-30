# v0.2.0-alpha.3 release assessment · 2026-12-30 UTC

[中文](release.zh-CN.md) · [Plan](../v0.2.0-alpha.3.en.md) · [Prior decision](../alpha.3-readiness.en.md) · [FUSE](README.md) · [Server](storage.md)

**Hold the release.** The new evidence supports continued lab testing of guarded sync and closed-stage reuse. Neither experiment is enabled by default. No tag or release candidate was created.

|Gate|New evidence and remaining work|
|---|---|
|W12–W14|No D2 resources were assigned to this run. Verify independent physical placement, separate Linux x86_64 client, dedicated volumes, TLS, routing and observed quorum. Repeat setup and cleanup, 360 cross-endpoint races per round, editor operations, loss of quorum, recovery and convergence within 300 s. One Docker VM cannot establish independence.|
|W15–W16|Both targeted workloads stayed within the +10% full-cycle p95 budget in three rounds against linked. N1 isolated fsync rose 12.95% pooled on the same code path. Repeat the complete size and operation matrix against the published alpha.2 package on native storage before promoting the experiment.|
|W17|Park improved all three full-cycle and fsync tails against in-memory reuse. The 64 MiB cold edit transfers 64 MiB down and 5 MiB up, reducing uploads by 92.19% and payload by 46.09% vs 128 MiB. A hit transfers 5 MiB. The lab meets the byte targets. Recheck the final path against whole PUT including persistent server cost, cache eviction, abrupt host failure, offline export and scoped orphan cleanup. The isolated storage probe measures conditional PUT only.|
|W18|Choose the shipped paths and build one clean candidate. Record archive SHA256, binary hashes and BUILDINFO. Pass normal CI and native checks, then run two consecutive complete N1/D1/D2 rounds with the same archive. Include stable read-only rollback, alpha.2 comparison and post-fix regressions. Two different feature builds on ARM64 cannot satisfy this gate.|

Stop promotion on any lost acknowledged write, overwritten conflict, partial publication, unrecoverable draft or automatic replay. Any reduction of the D2 requirement needs a separate scope decision. Keep [v0.1.0](https://github.com/dalexhu/rustfs-fuse/releases/tag/v0.1.0) as the read-only rollback reference.
