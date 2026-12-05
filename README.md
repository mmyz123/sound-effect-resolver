# Sound Effect Resolver

让 Agent 按意图挑音效的 WorkBuddy Skill：**库优先 → 程序化目录 → 离线合成 → QA 交付**。
既支持「给我一个确认点击音」这类模糊需求，也支持从 SEDS 设计文档精确合成指定音高、时长、LUFS 的音频。

## 特点

- 库优先：先用标签/关键词/语义匹配本地音效库，命中即返回，避免重复生成。
- 260 条程序化音效目录，纯代码资产，离线、确定性、可商用。
- 无重依赖：核心能力只依赖 Python 标准库 + numpy；`ffmpeg` 可选，用于真实 BS.1770 校验和格式转换。
- 精确合成：SEDS → 多引擎分发 → 24-bit WAV / OGG / Android raw，带响度与真峰值校验。
- 完整质量链：LUFS/dBTP、T60、BWF metadata、可听度、故障注入、伪影检测、A/B 置信度等。
- 136 个 MCP 工具 + 129 条中英文意图路由，可由 Agent 直接调用。
- 自检闭环：`smoke_test.py`（278 项回归）+ `project_check.py`（10 项一致性检查）。

## 安装为 WorkBuddy Skill

```bash
# 方式一：直接放到用户级 skills 目录
cp -r . ~/.workbuddy/skills/sound-effect-resolver

# 方式二：导入打包好的 .skill 文件（见项目首页或 Release）
```

依赖：Python 3.10+，numpy。可选：`ffmpeg`（响度校验/转码）。

## 快速开始

```bash
# 按意图挑音效（库未命中时自动走程序化目录或离线合成）
python scripts/resolve.py "确认点击音" --output ./click.wav

# 从设计文档精确合成
python scripts/validate_seds.py designs/multi_timer_seds.json --strict --json
python scripts/synth_seds.py designs/multi_timer_seds.json --out ./out --verify

# 回归与一致性自检
python scripts/smoke_test.py
python scripts/project_check.py

# 作为 MCP 服务启动
python scripts/mcp_server.py                          # stdio
python scripts/mcp_server.py --http 127.0.0.1:8765 --token <token>   # loopback HTTP
```

## 文档

- [`SKILL.md`](SKILL.md) — 完整能力说明、工作流、工具清单
- [`references/setup.md`](references/setup.md) — 库结构、许可门控、安装与 Provider
- [`references/agent-input-spec.md`](references/agent-input-spec.md) — 给开发 Agent 的设计输入规范
- [`references/workflow-extensions.md`](references/workflow-extensions.md) — 扩展工作流
- [`references/optimization-roadmap.md`](references/optimization-roadmap.md) — 优化路线与落地状态
- [`references/cc0-sources.md`](references/cc0-sources.md) — 音效资源来源与许可

本项目以 [CC0 1.0 Universal](LICENSE) 发布（公共领域贡献，可自由使用、修改、商用，无需署名）。音效资源来源见 `references/cc0-sources.md`；第三方素材仍以其各自许可为准。
