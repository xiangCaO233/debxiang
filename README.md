# debxiang

免费的 Debian APT 软件源，提供 uv、Zig、Ghostty、[Codex CLI](https://github.com/openai/codex)、[Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)、[OpenAI 官方 ChatGPT Linux 客户端](https://learn.chatgpt.com/docs/linux/linux-app)、[LLVM-MinGW](https://github.com/mstorsjo/llvm-mingw)、[Google Antigravity](https://antigravity.google)，以及 [Sunshine](https://github.com/LizardByte/Sunshine)。自动跟踪上游稳定版，无需软件下载订阅。

支持 **Debian 13（trixie）和 Debian sid（unstable）、amd64 / x86_64**。

软件包与签名 APT 索引已迁移到 NAS：`https://gitea.xiang233.top/assets/debxiang/`。GitHub Pages 只提供迁移说明，GitHub Releases 继续保留软件包归档。

已添加旧 GitHub Pages 软件源的用户，需要更新一次地址；签名密钥保持不变：

```bash
sudo sed -i 's|https://xiangcao233.github.io/debxiang/|https://gitea.xiang233.top/assets/debxiang/|g' /etc/apt/sources.list.d/debxiang.list
sudo apt update
```

| 软件包 | 用途 |
| --- | --- |
| `uv` | Python 项目和包管理，包含 `uv`、`uvx` |
| `zig` | 安装最新稳定版 Zig，自动依赖 `zig-stable` |
| `zig-stable` | Zig 编译器和标准库 |
| `ghostty` | Ghostty 桌面终端 |
| `codex-cli` | OpenAI Codex 终端编程助手，命令为 `codex` |
| `clash-verge` | Clash Verge Rev，GitHub 最新正式 Release 的原始 DEB |
| `chatgpt` | 官方 ChatGPT Linux 客户端，保留原始安装包 |
| `llvm-mingw` | Windows 交叉工具链，包含 Clang、LLD、UCRT sysroot 和 libc++ |
| `antigravity` | Google Antigravity App 官方 Linux 客户端（纯 Agent 版），命令为 `antigravity` |
| `antigravity-cli` | Google Antigravity CLI 终端工具，命令为 `agy` |
| `antigravity-ide` | Google Antigravity IDE 独立桌面应用，命令为 `antigravity-ide` |
| `sunshine` | LizardByte Sunshine 串流服务端（配合 Moonlight），GitHub 最新正式 Release 的 Debian trixie 原始 DEB |

## 添加软件源

如果之前使用 Griffo，请先禁用其软件源，避免 APT 继续从那里下载。

安装所需工具：

```bash
sudo apt update
sudo apt install ca-certificates curl gnupg
```

下载仓库公钥并核对指纹：

```bash
curl -fsSL https://gitea.xiang233.top/assets/debxiang/debxiang.asc -o /tmp/debxiang.asc
gpg --show-keys --with-fingerprint /tmp/debxiang.asc
```

公钥指纹应为：

```text
99CF 8537 1E76 2BA9 606A  112C B8F9 EC9D E4E6 67BC
```

添加签名密钥和软件源：

```bash
sudo install -d -m 0755 /etc/apt/keyrings
sudo gpg --dearmor --yes -o /etc/apt/keyrings/debxiang.gpg /tmp/debxiang.asc
sudo chmod 0644 /etc/apt/keyrings/debxiang.gpg
printf '%s\n' 'deb [arch=amd64 signed-by=/etc/apt/keyrings/debxiang.gpg] https://gitea.xiang233.top/assets/debxiang/ trixie main' \
  | sudo tee /etc/apt/sources.list.d/debxiang.list
sudo apt update
```

如果使用 **Debian sid（unstable）**，将上面源地址中的 `trixie` 改为 `sid` 即可（会提供适配 `libminiupnpc21` 等 sid 依赖的软件包版本，例如 `sunshine`）：

```bash
printf '%s\n' 'deb [arch=amd64 signed-by=/etc/apt/keyrings/debxiang.gpg] https://gitea.xiang233.top/assets/debxiang/ sid main' \
  | sudo tee /etc/apt/sources.list.d/debxiang.list
sudo apt update
```

## 安装和更新

按需安装，也可以一次安装全部工具：

```bash
sudo apt install uv zig ghostty chatgpt codex-cli clash-verge antigravity antigravity-cli antigravity-ide sunshine
```

检查和安装后续更新：

```bash
sudo apt update
sudo apt install --only-upgrade uv zig zig-stable ghostty chatgpt codex-cli clash-verge antigravity antigravity-cli antigravity-ide sunshine
```

APT 不会自动将已安装的软件降级。如果索引过旧导致下载失败，先运行 `sudo apt update` 再重试。

Ghostty 和 ChatGPT 安装后可从应用菜单启动，也可以在终端运行 `ghostty` 或 `chatgpt`。

安装 Codex CLI：

```bash
sudo apt install codex-cli
codex
```

首次运行按提示登录。软件包保留上游随附工具和资源，更新通过 APT 获取；软件源里只保留 Codex CLI 最新版。

## Clash Verge Rev

```bash
sudo apt install clash-verge
```

安装后从应用菜单启动 Clash Verge Rev。包名为 `clash-verge`，直接提供 GitHub 最新正式 Release 的 amd64 DEB，不重新编译或修改原包；软件源里只保留最新版。

## LLVM-MinGW

```bash
sudo apt install llvm-mingw
llvm-mingw-clang++ --version
```

每小时检查 `mstorsjo/llvm-mingw` 的正式发布。debxiang 校验 Linux x86_64 UCRT 制品的 SHA256 和大小，保留上游完整目录打包，在 Debian 13 容器中试装和链接通过后发布。包版本使用上游的日期标签。

工具链安装在 `/usr/lib/llvm-mingw`。该目录的 `bin/` 包含按 Windows 目标三元组命名的编译器及配套工具。系统命令 `llvm-mingw-clang` 和 `llvm-mingw-clang++` 默认面向 Windows x86_64。原生 LLVM 包可以并存。

MusicMapMaker-Next 现有构建脚本可以通过 `LLVM_MINGW_ROOT=/usr/lib/llvm-mingw` 指定此安装。Vulkan SDK 和项目预编译依赖仍由 MMM 构建环境提供。

## ChatGPT 客户端

这里提供的是 OpenAI 官方 Linux 客户端原包。使用时需要登录 ChatGPT，账户与服务按 OpenAI 的规则使用。

官方安装包默认还会添加 OpenAI 自己的 APT 软件源。如果希望只使用 debxiang，请在首次安装前创建或编辑 `/etc/default/chatgpt`，将其中的设置改为：

```text
repo_add_once="false"
```

## 移除软件源

```bash
sudo rm /etc/apt/sources.list.d/debxiang.list
sudo rm /etc/apt/keyrings/debxiang.gpg
sudo apt update
```

移除软件源不会卸载已有软件。需要卸载时，运行 `sudo apt remove` 并指定软件包名。

[软件源站点](https://gitea.xiang233.top/assets/debxiang/index.html) · [软件包归档](https://github.com/xiangCaO233/debxiang/releases) · [NAS 运维说明](docs/nas-storage.md)
