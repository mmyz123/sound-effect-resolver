# AGENTS.md · 给任意 AI Agent 的项目入口

本文件是**agent 无关的通用入口**。Claude Code、Cursor、Codex、Gemini CLI、Cline、WorkBuddy 或其它能读取项目级指令的 agent，都按本文件理解这个项目。

**你的任务**：用户说「给我一个确认点击音 / 爆炸声 / 雨声环境音」这类模糊需求，或拿来一份 SEDS 设计文档要精确音频时，按下面的流程挑音效或合成，产出可直接用的 WAV/OGG，并说明来源与许可。

---

## 1. 先读文档（按顺序，别跳过）

| 文件 | 什么时候读 |
|---|---|
| `SKILL.md` | **总纲**：库优先→程序化目录→离线合成的工作流、许可门控、SEDS 路径、工具清单。先读它建立全局观。 |
| `README.md` | 安装方式、快速上手命令、项目结构一览。 |
| `references/setup.md` | 库结构、许可门控规则、Provider 与安装细节。 |
| `references/agent-input-spec.md` | 拿到设计文档要精确合成时：SEDS 输入规范、字段约束。 |
| `references/workflow-extensions.md` | 要用扩展能力（BWF/空间化/听诊/交付门禁等）时查对应章节。 |
| `references/optimization-roadmap.md` | 想知道某能力的落地状态或后续优化方向时。 |

命令里的 `scripts/xxx.py` 都从仓库根目录运行。

## 2. 环境自检（第一次或与用户环境不符时）

```bash
python scripts/project_check.py --no-copy   # 仓库一致性：语法/注册表/CLI 路由/文档/回归基线（需 numpy）
python scripts/smoke_test.py                # 302 项回归，需 numpy
```

两个自检脚本都只需要 numpy（一致性检查会 import `mcp_server` 读注册表）；ffmpeg 可选，仅用于真实 BS.1770 响度校验和格式转换，缺了会自动降级。依赖见 `requirements.txt`。

## 3. 工作流（顺序不可颠倒）

```
模糊意图：
  1) 匹配本地库 library/index.json（标签/关键词/语义，含许可门控）
  2) 未命中 → 程序化目录 library/procedural_bank.json（260 条，离线、确定性）
  3) 仍未命中 → 离线合成器兜底（numpy-only，无需 API key）
  4) 结果写回 library/index.json，同样的请求下次直接命中

精确规格（SEDS 设计文档）：
  validate_seds.py 校验 → synth_seds.py 分发合成 → --verify 真实响度校验 → 交付
```

**铁律**：
- **库优先**：能在本地库或程序化目录里找到许可合适的，就别调用生成模型或联网 API。
- **许可门控**：`--commercial` 时只接受 `royalty_free` / `commercial_safe`；不合规就走合成，不要静默用非商用素材。
- **确定性优先**：程序化目录和离线合成器是确定性的（同输入同输出 sha256），优先于任何外部模型。
- **不造数**：HRIR、设备频响、听者实验、房间样本这类需要真实测量的数据，只通过 `measured_data.py` 导入；未导入的状态标 ADVISORY，不要用随机数冒充测量值。
- **写回要带标签**：生成的音效写回库时带上 sceneTags/keywords，否则下次还是 miss。

## 4. 判断层：你负责的部分

脚本给的是候选和指标，判断由你做：

1. 读用户意图，判断是**模糊需求**还是**精确规格**。后者走 SEDS 路径，不要用文本生成模型（扩散模型打不准音高/时长/LUFS）。
2. 库命中后看 `license` 与场景是否真的对得上，别只看分数。
3. 交付前用 `inspect_audio.py` / `qa_report.py` 看响度、真峰值、时长；多段合成用 `compose.py`。
4. 需要空间化、混响、无障碍检查、伪影检测时用对应工具，见 `references/workflow-extensions.md`。
5. 用户要看/要听结果时，直接打开桌面控制台，别只贴路径：
   `open_console`（MCP）或 `python scripts/sfx.py launch_ui --tab specs --select <file>`。
   窗口已在运行会复用并切视图，不会开第二个。`tab` 取 `overview|library|specs|convert|system`。

## 5. 输出

交付可用的音频文件（默认 WAV，>120ms 可导出 OGG），并说明：来源（library / procedural_bank / generated / seds）、许可、关键指标（LUFS / 真峰值 / 时长）。若用了 ADVISORY 级数据，明确告诉用户这是建议值而非实测值。

## 6. 边界

- 不联网下载版权不明的素材；第三方素材按其各自许可使用。
- 不把真实测量数据当成可推断的量；没有导入就标 ADVISORY。
- 不覆盖用户已有音频文件，除非用户明确要求。
- 音效资源来源见 `references/cc0-sources.md`；代码许可见 `LICENSE`（MIT）。

## 7. 修改本仓库时

- 新增工具要同时做四件事：写 `scripts/<name>.py`、在 `scripts/mcp_server.py` 注册、在 `SKILL.md` 工具清单里列出、在 `scripts/sfx.py` 加中英文路由（若需要按意图触发）。
- 改完跑 `python scripts/project_check.py --no-copy`，它会自动校验注册表、CLI 路由、SKILL.md 枚举、回归基线常量四者对账。
- 新增工具若改变了工具总数，同步更新 `SKILL.md` 的 "Expose … tools" 段落和 `scripts/smoke_test.py` 的 `EXPECTED_MCP_TOOLS`。
- 重新打包 `.skill` 后要再跑一次 `project_check.py`（不加 `--no-copy` 会同时校验用户级副本）。
- 详细约定见 [CONTRIBUTING.md](CONTRIBUTING.md)。
