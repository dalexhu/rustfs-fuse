# Security policy / 安全报告

Use [GitHub private vulnerability reporting](https://github.com/dalexhu/rustfs-fuse/security/advisories/new)
for a suspected access-control failure, credential exposure, path escape or
other vulnerability in rustfs-fuse. Do not post exploit details in a public
issue or pull request.

Include the affected release or commit, OS and FUSE version, minimal steps
using a disposable bucket, impact and any suggested fix. Replace credentials,
signed URLs, endpoints, object names and customer data with synthetic values.
If credentials were exposed, revoke or rotate them through the issuer.

Maintainers should reproduce privately on the current release and main,
coordinate a fix and regression test with the reporter, then agree on
disclosure timing before publishing details. This independent project
cannot triage private reports on behalf of the RustFS server maintainers.

如发现权限绕过、凭据泄露、路径逃逸等安全问题，请使用上方 GitHub 私密入口。
请提供版本、环境、影响和脱敏的最小复现步骤。请勿公开提交漏洞细节、真实数据或密钥。
