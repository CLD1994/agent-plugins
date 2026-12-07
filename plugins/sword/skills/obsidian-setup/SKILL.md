---
name: obsidian-setup
description: 指导如何安装 Obsidian 并启用 Obsidian CLI。当需要安装 Obsidian 或启用 Obsidian CLI 时使用。
---

# Obsidian 与 CLI

Obsidian CLI 随 Obsidian Desktop 提供，并依赖 Desktop 运行。不要用同名的第三方命令行工具或用于同步的 Obsidian Headless（`ob`）替代它。Obsidian 提供的 Agent Plugin 目前只包括了 Agent Skills，并没有直接提供 Obsidian 本身。

**注意：一定要先保持 Obsidian Desktop 运行，然后才能使用 Obsidian CLI。**

## 安装 Obsidian

### Windows

通过 `winget` 安装：

```powershell
winget install --id Obsidian.Obsidian --exact --scope user --silent --accept-package-agreements --accept-source-agreements
```

#### WSL

WSL 复用 Windows 上的 Obsidian, 不必重复安装。
在没有启动 CLI 功能之前，在 WSL 里执行 `Obsidian.com` 会提示找不到命令。

### Linux

从 [obsidian-releases](https://github.com/obsidianmd/obsidian-releases/releases) 下载匹配架构的安装包进行安装。默认下载最新的稳定版本。

#### Headless

1. 若二进制提示缺动态库，用 `ldd` 定位然后补齐依赖
2. 启动 Desktop 时先使用 `--ozone-platform=headless --disable-gpu`；如果确认是容器内 Chromium 沙箱初始化失败，只在获专门同意、隔离且非 root 的可信试验容器内才考虑加 `--no-sandbox`。它会关闭 Chromium 沙箱，不用于桌面或敏感 Vault，不借此启用特权模式或扩大容器能力。
3. Desktop 与 CLI 以同一用户、同一配置及可达的本地 Socket 运行。当 `XDG_RUNTIME_DIR` 未设置时，Socket 会回退到 `$HOME/.obsidian-cli.sock`。

### MacOS

通过 `Homebrew Cask` 安装：

```bash
brew install --cask --no-ask obsidian
```

## 启用 CLI 功能

Obsidian 将全局设置存储在系统文件夹中。系统文件夹的位置取决于目前使用的操作系统。

- Windows: `%APPDATA%\obsidian\`
- Linux: `$XDG_CONFIG_HOME/obsidian/ or ~/.config/obsidian/`
- macOS: `/Users/yourusername/Library/Application Support/obsidian`

如果没有 `obsidian.json` 则新建，然后向其追加下列配置：

```json
{
  "cli": true
}
```

## 添加 Vault

向 `obsidian.json` 追加下列配置：

```json
{
  "vaults": {
    "unique-id": {
      "path": "/absolute/path/to/vault_name"
    }
  }
}
```

上述 `unique-id` 的示例值为 `fc53c801ed69b668`
