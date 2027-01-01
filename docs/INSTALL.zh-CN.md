> **Language:** [English](../INSTALL.md) | [한국어](INSTALL.ko.md) | [日本語](INSTALL.ja.md) | **简体中文**

# QMH 快速安装

解压发布版 ZIP 后，在解压目录中运行安装脚本。需要 **Python 3.11 及以上版本**，无需 `pip` 安装或管理员权限。

## Windows

双击 `install.cmd`，或在命令提示符中运行：

```bat
install.cmd
install.cmd status
```

QMH 会通过 Windows 任务计划程序在登录时无窗口自动启动（需要标准 Python 安装自带的 `pythonw.exe`）。

## Linux · macOS

在解压目录中打开终端并运行：

```sh
sh install.sh
sh install.sh status
```

- **Linux**：通过 `systemd --user` 运行（Cinnamon/XApp + GTK 3 桌面会显示托盘图标）。
- **macOS**：通过用户级 `launchd` LaunchAgent 在登录时自动启动。

## 使用与管理

- **无需逐个项目配置**：在支持的编程 Agent 中打开任意常规项目即自动生效；系统目录、临时目录、`Downloads` 与 `~/.ssh` 会自动排除。
- **不污染代码仓库**：索引、会话账本、`HANDOFF.md` 与 `beads.jsonl` 均保存在 `~/.qmh/projects/<项目哈希>/`。
- **检查状态**：运行 `qmh status` 与 `qmh doctor`（Codex 首次使用需在 `/hooks` 中手动信任）。
- **暂停 / 恢复 / 卸载**：`qmh off` / `qmh on` / `qmh uninstall`（若未加入 `PATH`，可使用 `sh install.sh off` 或 `install.cmd off`）。
