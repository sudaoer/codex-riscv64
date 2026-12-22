# Linux/riscv64 版 Codex

本项目提供 Codex 的非官方预编译包，适用于运行 Linux 的 RV64GC 系统，构建目标为 `riscv64gc-unknown-linux-musl`。 [上游 OpenAI Codex](https://github.com/openai/codex)

## 安装与更新

准备好 `curl`、`python3`、`tar` 和 `sha256sum`，运行以下命令安装或更新到最新版本。

```sh
curl -fsSL https://github.com/sudaoer/codex-riscv64/releases/latest/download/install.sh | sh
```

国内可从 [CNB 镜像](https://cnb.cool/sudoer/codex-riscv64/-/releases) 安装或更新。指定版本时请使用镜像中已有的标签。

```sh
curl -fsSL https://cnb.cool/sudoer/codex-riscv64/-/git/raw/main/scripts/install.sh |
  CODEX_RISCV64_RELEASE_BASE=https://cnb.cool/sudoer/codex-riscv64/-/releases sh
```

安装器校验下载包的 SHA-256，并将 `codex` 链接放在 `~/.local/bin`。如果当前终端找不到 `codex`，先执行 `export PATH="$HOME/.local/bin:$PATH"`。

如需安装指定版本或切换回旧版，从发布列表复制 `riscv-vX.Y.Z-rN` 标签并替换命令中的 `TAG`。 [版本与下载](https://github.com/sudaoer/codex-riscv64/releases)

```sh
curl -fsSL https://github.com/sudaoer/codex-riscv64/releases/latest/download/install.sh | sh -s -- --version TAG
```

## 开始使用

```sh
codex --version
codex
```

首次运行时按提示登录。Codex CLI 支持 ChatGPT 账号和 API 密钥登录。 [Codex 认证文档](https://learn.chatgpt.com/docs/auth)

可在发布页下载独立的 app-server 和 Responses API proxy 包。发布来源与校验方式见安全策略。 [最新发布](https://github.com/sudaoer/codex-riscv64/releases/latest) · [安全策略](./SECURITY.md)
