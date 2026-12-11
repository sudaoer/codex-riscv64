# 安全策略

本仓库发布非官方下游二进制包。发现可能影响发布完整性、安装器、工作流权限或内置沙箱的问题，请通过 GitHub 安全公告私下报告。 [提交安全报告](https://github.com/sudaoer/codex-riscv64/security/advisories/new)

本项目支持最新的下游正式版。上游安全修复经过补丁适配、构建及 QEMU 验证后随下游版本发布。

将下载的软件包和 `SHA256SUMS` 放在同一目录，运行以下命令校验已下载的文件。

```sh
sha256sum --ignore-missing -c SHA256SUMS
```

对于 GitHub Actions 构建的主安装包，还可以核验构建证明。

```sh
gh attestation verify codex-package-riscv64gc-unknown-linux-musl.tar.gz --repo sudaoer/codex-riscv64
```
