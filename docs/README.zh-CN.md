> **Language:** [English](../README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | **简体中文**

# Quota-Multiplier Harness (QMH)

**面向编程 Agent 的纯本地、零 API Key 配额优化 Sidecar** — 在保持 Claude Code、Google Antigravity、OpenAI Codex、OpenCode、Cursor、Orca、Cline、Roo Code、Zed 测试通过率的前提下，减少无效探索轮次、保护 Prompt Cache 并消除重复上下文传输。

## 核心亮点
- **实测结果（`GPT-6.2 Sol xhigh`，初始 2 任务成对测试，通过率 100%）**：总轮次 **-32.4%**（37 → 25），缓存读取 Token **-54.9%**（832,478 → 375,594），输出 Token **-37.6%**（4,446 → 2,774）。
- **零外部依赖**：基于 Python 3.11+ 标准库与 SQLite WAL，内置严格 Fail-Open 保护（异常时自动 `exit 0`），绝不阻塞宿主 Agent。
- **全局自动生效且不污染仓库**：自动排除系统目录、临时目录、Downloads 与 SSH 路径，所有状态隔离存储在 `~/.qmh/projects/<哈希>/`。

## 快速开始

```sh
# Linux / macOS
sh install.sh

# Windows（或直接双击 install.cmd）
install.cmd
```

常用命令：`qmh status` / `qmh doctor` / `qmh off` / `qmh on` / `qmh uninstall`

详细安装指南：[docs/INSTALL.zh-CN.md](INSTALL.zh-CN.md) · 完整英文文档：[README.md](../README.md) · 开源协议：[MIT](../LICENSE)
