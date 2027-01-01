> **Language:** [English](../README.md) | [한국어](README.ko.md) | **日本語** | [简体中文](README.zh-CN.md)

# Quota-Multiplier Harness (QMH)

**コーディングエージェント向けの完全ローカル・APIキー不要のクォータ最適化サイドカー** — Claude Code、Google Antigravity、OpenAI Codex、OpenCode、Cursor、Orca、Cline、Roo Code、Zed のテスト通過率を維持しながら、探索ターン数・キャッシュミス・重複コンテキスト送信を削減します。

## 主な特徴
- **実測結果（`GPT-6.2 Sol xhigh`、初期2タスク比較、テスト通過率 100%）**: 総ターン数 **-32.4%**（37 → 25）、キャッシュ読取トークン **-54.9%**（832,478 → 375,594）、出力トークン **-37.6%**（4,446 → 2,774）。
- **外部依存ゼロ**: Python 3.11+ 標準ライブラリと SQLite WAL のみで動作し、異常時は必ず Fail-Open（`exit 0`）でエージェントを妨げません。
- **PC全体へ自動適用**: システム・一時・Downloads・SSH パスを自動除外しつつ、対象プロジェクトで自動有効化。状態は `~/.qmh/projects/<ハッシュ>/` に分離保存されます。

## クイックスタート

```sh
# Linux / macOS
sh install.sh

# Windows（または install.cmd をダブルクリック）
install.cmd
```

確認・管理コマンド: `qmh status` / `qmh doctor` / `qmh off` / `qmh on` / `qmh uninstall`

詳細インストールガイド: [docs/INSTALL.ja.md](INSTALL.ja.md) · 英語フルドキュメント: [README.md](../README.md) · ライセンス: [MIT](../LICENSE)
