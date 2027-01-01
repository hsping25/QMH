> **Language:** **English** | [한국어](docs/INSTALL.ko.md) | [日本語](docs/INSTALL.ja.md) | [简体中文](docs/INSTALL.zh-CN.md)

# QMH Quick Install

Extract the release ZIP and run the installer from the extracted folder. **Python 3.11 or newer** is required; no `pip` install or administrator privileges are needed. The Python interpreter used for installation must live outside the extracted folder.

## Windows

Double-click `install.cmd`, or run from Command Prompt:

```bat
install.cmd
install.cmd status
```

QMH registers a windowless Windows Task Scheduler job at user sign-in (`pythonw.exe` from a standard Python installation is required for windowless startup).

## Linux · macOS

Open a terminal in the extracted folder and run:

```sh
sh install.sh
sh install.sh status
```

- **Linux**: Runs via `systemd --user`. On desktops with Cinnamon/XApp + GTK 3, a system tray icon appears for one-click toggle.
- **macOS**: Starts automatically at login via a user `launchd` LaunchAgent.

## Usage & Management

- **Zero per-workspace setup**: QMH activates automatically whenever you open an eligible project in a supported coding agent. System, temporary, `Downloads`, and `~/.ssh` paths are excluded automatically (you can run the installer directly from your Downloads folder).
- **Clean state storage**: Indexes, session ledgers, `HANDOFF.md`, and `beads.jsonl` are stored privately under `~/.qmh/projects/<project_hash>/` without cluttering your repositories. Run `qmh status --json` inside a project to inspect `state_dir`.
- **Verify connection**: Run `qmh status` and `qmh doctor`. The installer configures only agents already present on your machine; native host approvals (such as Codex `/hooks` trust) still apply.
- **Pause / Resume / Uninstall**: Use `qmh off`, `qmh on`, and `qmh uninstall`. If `qmh` is not on `PATH`, pass the subcommand to the installer (`sh install.sh off` or `install.cmd off`).
- **Upgrading**: Extract the new release ZIP and run the same install command. Pause state and existing configuration are preserved.
