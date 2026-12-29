# Contributing to rustfs-fuse / 参与贡献

English and 中文 are welcome. This independent Linux FUSE client defaults to read-only
access. The alpha series also offers opt-in experimental writes. Start with the [README](README.md), [roadmap](docs/roadmap.zh-CN.md)
and [open issues](https://github.com/dalexhu/rustfs-fuse/issues).
For suspected vulnerabilities use [private reporting](SECURITY.md).

## Before opening an issue

Search for an existing report and add new evidence there. Otherwise
[choose an issue form](https://github.com/dalexhu/rustfs-fuse/issues/new/choose).
For mount problems, give the client commit, RustFS version, Linux kernel,
architecture, FUSE version, operation and errno. Use synthetic object names.
Compare the same operation over direct S3 when possible. Keep credentials,
signed URLs, private hosts and customer data out of logs, screenshots and diffs.

For performance reports, give a paired baseline, workload, concurrency,
cache settings, repetitions, completion counts and correctness checks.
Separate S3 request counts from latency and throughput.

## Make a change

1. Fork the repository and branch from current main. Discuss CLI changes,
   caching semantics or new dependencies before substantial work.
2. Keep each PR focused. For a fix, add a test that fails before the patch.
   Preserve directory precedence, read-only behavior, conditional reads and
   error reporting. Explain any changes in visible behavior.
3. Use the pinned Rust toolchain via rustup, a C toolchain, CMake and make.
   Run these checks from the repository root on Linux.

```sh
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo build --locked --all-targets
git diff --check
```

For mount or S3 changes, follow [the integration instructions](README.md#integration-and-release-checks).
Use only a trusted, isolated Docker host with FUSE and disposable test data.
Never run unreviewed fork code with SYS_ADMIN or real storage credentials.
Report missing hardware or exit 77 as unverified. CI alone does not verify
a mount. Documentation-only changes should check links, examples and formatting.

4. Open a PR against main. Link the issue if available. Include actual commands,
   results and remaining gaps. New contributions use the project's
   [Apache-2.0 license](LICENSE). Include attribution for third-party material.

## Maintainer triage

- Check for sensitive content before requesting logs. Move security discussions
  to the private reporting channel.
- Classify reports as bug, enhancement, documentation or question. Ask for a
  minimal reproduction, link duplicates and explain closures. Use good first
  issue only for scoped work with clear acceptance tests.
- Review read-only safety and compatibility, confirm relevant CI results and
  record mount coverage. Close fixed reports with a link to the patch and
  identify the first release containing the fix when available.

## 中文速览

客户端默认只读，alpha 系列可显式启用实验性读写。先搜索重复问题。可用中文提交缺陷、性能对照、改进建议和使用问题。
请提供版本、架构、脱敏复现步骤和预期结果。安全问题走[私密报告](SECURITY.md)。
从 main 新建分支，每个 PR 解决一个问题。修复附回归测试，性能改动附同条件基线。
按上面的命令检查格式、Clippy、测试和构建。涉及挂载时仅在可信隔离环境验证，
写清实际测试平台和未验证项。请勿把凭据、签名 URL 或真实业务数据放入仓库。
