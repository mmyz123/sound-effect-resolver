# 变更记录

本文件记录仓库层面的重要变化。单个工具的算法细节留在 `SKILL.md` / `references/workflow-extensions.md`，不在这里重复。

## Unreleased — 仓库结构整理

- 按主流开源仓库规范补齐 `AGENTS.md` / `pyproject.toml` / 顶层 `requirements.txt` / `CHANGELOG.md` / `CONTRIBUTING.md` / `SECURITY.md`。
- 新增 `.github/workflows/ci.yml` 与 `.pre-commit-config.yaml`，把回归测试、一致性自检、语法编译固化为提交前与 CI 门禁。
- 清理冗余副本：根目录两份 SEDS（与 `designs/` 完全同哈希）、根目录旧版 `seds.schema.json`（`references/seds.schema.json` 是被引用的更新版）。
- 完善 `.gitignore`：补 `.vscode/`、`.idea/`、`*.swp`、`.env`、`*.token` 等条目。
- 许可由 CC0 改为 MIT。

## 1.0.0 — 首次公开发布

- 库优先 / 程序化目录 / 离线合成 三层音效解析链路，136 个 MCP 工具、129 条中英文意图路由。
- SEDS 设计文档精确合成：多引擎分发、24-bit WAV / OGG / Android raw 交付、EBU R128 响度与真峰值校验。
- 质量与交付链：BWF 元数据、听度估计、空间化/HRTF、房间混响、伪影检测、故障注入、无障碍模拟、A/B 置信度。
- 工程能力：确定性变体包、语义 diff、覆盖规划、复现胶囊、SFX-BOM、发布门禁、版本化工作区与撤销。
- 自检闭环：287 项冒烟回归 + 10 项仓库一致性检查。
