> **Language:** [English](../INSTALL.md) | [한국어](INSTALL.ko.md) | **日本語** | [简体中文](INSTALL.zh-CN.md)

# QMH クイックインストール

リリース ZIP を展開し、展開したフォルダ内でインストーラーを実行します。**Python 3.11 以上**が必要で、`pip` インストールや管理者権限は不要です。

## Windows

`install.cmd` をダブルクリックするか、コマンドプロンプトで実行します。

```bat
install.cmd
install.cmd status
```

Windows タスクスケジューラに登録され、サインイン時にウィンドウなしで自動起動します（`pythonw.exe` が必要）。

## Linux · macOS

展開したフォルダでターミナルを開き、以下を実行します。

```sh
sh install.sh
sh install.sh status
```

- **Linux**: `systemd --user` で動作します（Cinnamon/XApp + GTK 3 環境ではトレイアイコンを表示）。
- **macOS**: ユーザー `launchd` LaunchAgent によりログイン時に自動起動します。

## 使い方と管理

- **プロジェクト設定不要**: 対応エージェントで対象プロジェクトを開くと自動で有効になります。システム・一時フォルダ・`Downloads`・`~/.ssh` は自動除外されます。
- **リポジトリを汚さない保存**: インデックスや `HANDOFF.md`、`beads.jsonl` は `~/.qmh/projects/<ハッシュ>/` に保存されます。
- **状態確認**: `qmh status` と `qmh doctor` で接続状況を確認できます（Codex では初回のみ `/hooks` での信頼承認が必要）。
- **一時停止・再開・削除**: `qmh off` / `qmh on` / `qmh uninstall`（`PATH` 未登録時は `sh install.sh off` など）。
