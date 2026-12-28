# W06 · Native Linux x86_64 release baseline

[简体中文](README.zh-CN.md) · [Plan](../v0.2.0-alpha.2.en.md) · [First passing run](https://github.com/dalexhu/rustfs-fuse/actions/runs/52387225197)

On 2026-12-28 the published alpha.1 package passed all 15 standalone checks and one offline recovery check on a GitHub-hosted Ubuntu 24.04 x64 VM. The host reported AMD EPYC 9V74, Microsoft virtualization, Linux 7.0.0-1020-azure and a local x86_64 Docker daemon sharing the kernel. Debian 13 ran the amd64 executable directly. The [original release verification](../v0.2.0-alpha.1-release.en.md) used emulation.

The workflow checked the release tag against `5ba84ba868f425be229eef573f8341048e3e5c41`, the archived SHA-256, BUILDINFO, ELF, both package checksums and the amd64 RustFS image. [Selected output](baseline.txt) includes the platform digest and real mount results. A non-root user exercised both Vim save modes, sed -i, random writes with four checkpoints, conflicts, remount and read-only rollback. A separate non-root container without networking exported a synthetic pending draft and compared its bytes.

## Repeat

Use [Native validation](../../.github/workflows/native.yml) on a trusted revision after the workflow reaches the default branch. The job installs FUSE tools if needed, checks a pinned mc bottle, uses the system ELF loader for that bottle, and calls `bash lab/native.sh` with a read-only GitHub token. The optional arguments are a published alpha tag and its full commit. The host checks deliberately reject local ARM emulation and remote Docker contexts.

The first attempts exposed a missing loader path in the mc bottle and a mount failure under Docker's default AppArmor profile. The script changes only the disposable FUSE worker launch in a temporary export of the tagged harness. That worker receives /dev/fuse, SYS_ADMIN and an unconfined AppArmor profile. Use a disposable trusted runner. The release binaries and host profile are unchanged.

The temporary branch used a push trigger and shell tracing. The retained workflow is manual only and omits tracing. This result covers one RustFS node. See [W07](../w07/README.md) for cluster setup.
