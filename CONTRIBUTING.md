# 贡献指南

欢迎改进音效解析链路、补充工具或完善文档。所有贡献都应保持"离线可用、确定性优先、许可清晰"这三条底线。

## 你可以贡献什么

| 类型 | 放在哪里 | 要求 |
|---|---|---|
| 新增解析/合成工具 | `scripts/<name>.py` | 纯函数式、确定性；依赖只许标准库 + numpy；ffmpeg 仅可选 |
| 新增 MCP 工具 | `scripts/mcp_server.py` 的 `TOOLS` 注册表 | 同时更新 `SKILL.md` 工具清单与 `scripts/smoke_test.py` 的 `EXPECTED_MCP_TOOLS` |
| 新增意图路由 | `scripts/sfx.py` 的 `ROUTES` | 中英文关键词都要覆盖；不要重复已有路由 |
| 补音效库条目 | `library/index.json` | 必须写明 `license`、`source`、`sceneTags`；版权不明的素材不要提交 |
| 文档 | `SKILL.md` / `references/` | 新增能力写进 `references/workflow-extensions.md` 的下一个连续章节号 |

## 提交前检查

```bash
python scripts/project_check.py --no-copy   # 10 项一致性自检，需 numpy
python scripts/smoke_test.py                # 278 项回归，需 numpy
```

`project_check.py` 会自动校验：脚本语法、未使用/缺失 import、MCP 注册表、CLI 路由目标、`SKILL.md` 工具枚举、回归基线常量、文档章节编号连续性、`.skill` 包内容一致性。新增工具后报告 FAIL 说明某处没同步，按提示修。

安装 pre-commit 后这些门禁会在每次提交前自动跑：

```bash
pip install pre-commit && pre-commit install
```

## 硬性约束

- **依赖**：核心能力不得引入 audiocraft / torch / sentence-transformers 等重依赖；语义检索用零依赖 hash embedding，生成用离线合成器。
- **确定性**：同输入必须同输出（sha256 一致）；不要用随机种子之外的时间/环境噪声。
- **许可**：提交第三方素材必须附来源与许可；`non_commercial` 素材不得用于 `--commercial` 路径。
- **实测数据**：HRIR、设备频响、听者实验、房间样本只通过 `measured_data.py` 导入，未导入标 ADVISORY，不得造数。
- **敏感信息**：不提交 API key、token、本机绝对路径、私有库地址。发布副本用 `example.com` 等占位符。

## 目录约定

```
scripts/        全部工具脚本（扁平，无包结构）
references/     深度文档 + 机器可读 schema
designs/        SEDS 设计文档（唯一真相源）
library/        音效库索引 + 程序化目录 + 声音文件
specs_output/   已生成的音效包（master/delivery/android_raw）
```

根目录的 `SKILL.md` 是 skill 总纲，`AGENTS.md` 是 agent 入口，两者必须一致。
