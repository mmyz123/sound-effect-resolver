# 音效设计方案 · 开发 Agent 输入规范 (SEDS Spec)

> 本文档是给「开发软件的 agent」用的输入规范。开发 agent 在开发功能时，按本规范产出
> **结构化的音效设计方案（Sound Effect Design Scheme, 简称 SEDS）**，交给「设计助手 /
> sound-effect-resolver」按规范实际生成音频文件（WAV / OGG）。
>
> 设计助手侧的消费链路见第 5 节；机器可读的字段约束见同目录 `seds.schema.json`。

---

## 1. 目的与角色分工

**问题**：开发 agent 通常只写 `playSound("beep")` 或 `SoundManager.play("click")`，
缺语义、缺参数、缺许可要求，下游无法稳定生成符合产品调性的音效。

**解决**：开发 agent 产出 SEDS 文档 —— 描述「什么时候响、传达什么感受、用什么音色/音高/
响度」，由设计助手走「库优先 → 参数化合成 → 离线兜底」生成最终音频。

| 角色 | 职责 |
|---|---|
| **开发 agent（本文档的读者）** | 负责功能与交互逻辑；产出 SEDS（描述触发、语义、技术参数） |
| **设计助手 / sound-effect-resolver（下游）** | 消费 SEDS，匹配音效库或参数化合成，输出最终音频文件 |

---

## 2. SEDS 文档结构

每个功能模块一组 SEDS。结构分两部分：**元信息（module）** + **音效条目数组（sfx[]）**。

### 2.1 元信息 module

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | ✓ | 模块/功能名，如「番茄钟」「结算页」 |
| `platform` | ✓ | mobile / desktop / web / game / other |
| `defaults` | | 该技术约束会被每条 sfx 继承，未写则取全局默认 |
| `defaults.sample_rate` | | 默认 48000 |
| `defaults.channels` | | mono / stereo，默认 mono |
| `defaults.true_peak_db` | | 真峰值上限 dBTP，默认 -1.0 |
| `defaults.format` | | wav / ogg，默认 wav |

### 2.2 音效条目 sfx[]（每条一个音）

| 字段 | 必填 | 说明 / 取值 |
|---|---|---|
| `id` | ✓ | 唯一标识，正则 `^[a-z][a-z0-9_]*$`（如 `sfx_timer_complete`、`ui_switch_on`） |
| `trigger` | ✓ | 触发场景 / 用户动作（一句话），如「25 分钟计时结束」 |
| `intent` | ✓ | 要传达的情绪/语义：confirm / success / warning / error / alert / prompt / transition / ambient |
| `category` | ✓ | ui / alert / gameplay / ambient / feedback / other |
| `license` | ✓ | **commercial_safe**（可商用可再分发）/ **royalty_free** / **any** |
| `kind` | | 合成类型（**决定派发到哪个引擎**）：struck / glide / bell / airflow。给出时走精确合成器；缺省按 `timbre` 走偏音/振荡器合成 |
| `wave` | | 振荡器波形（`kind`=glide 时用）：sine / triangle / square / saw / noise |
| `timbre` | | 音色：marimba / bell / sine / triangle / square / noise / bandpass / wood / metal / custom |
| `pitch` | | 音名（C5）或频率（Hz）；多音序列用 `C5→E5→G5` 或 `C5->E5->G5`（两种箭头等价，均可解析） |
| `contour` | | 音高走向：up / down / v-shape / flat / none |
| `envelope` | | 包络（毫秒）：`{attack_ms, decay_ms, sustain_ms, release_ms}` |
| `duration_ms` | | 总时长（毫秒） |
| `loudness_lufs` | | 目标响度 LUFS（集成响度） |
| `true_peak_db` | | 真峰值上限 dBTP，缺省继承 defaults（-1.0） |
| `tier` | | 设计分组/梯队标签（如 first / second / tick），仅用于组织，不影响合成 |
| `throttle_ms` | | 调用方节流间隔（元数据，不影响合成；如滚轮 tick 需 ≥60ms） |
| `channel` / `sample_rate` | | 缺省继承 defaults |
| `fallback` | | 库无对应时的兜底指示（如「用离线合成造木质咚声」） |
| `notes` | | 其他：盲听验收要点、与其他音的区分度，以及**逐音时序**（如「三音起点 0/105/215ms」）——合成器会解析这里的时间点 |

**强制规则（开发 agent 必须遵守）**
1. 禁止只写「beep / click / 提示音」这类无语义标签 —— 必须给 `trigger` + `intent`。
2. 需要可商用就标 `commercial_safe`，否则下游无法保证合规。
3. 凡是「精确音效」（确定音名/时序/响度），必须给 `pitch` / `envelope` / `loudness_lufs` / `duration_ms`，不要只说「清脆的提示音」——模糊描述只能走离线兜底，验收大概率不过。

---

## 3. 输出格式（二选一）

### 3.1 JSON（推荐，可直接被合成脚本消费）
字段与 `seds.schema.json` 一致。示例见第 7 节。

### 3.2 Markdown（人类可读，便于评审）
用如下表格，每行一条 sfx：

```
| id | trigger | intent | category | license | timbre | pitch | envelope | dur(ms) | LUFS | tp |
| sfx_timer_complete | 25分钟计时结束 | success | feedback | commercial_safe | marimba | C5→E5→G5 | a5 d110 s0 r40 | 1450 | -16 | -1 |
```

`envelope` 简写：`a`=attack `d`=decay `s`=sustain `r`=release，单位 ms。

---

## 4. 字段取值词典（供开发 agent 统一用词）

- **intent**：confirm / success / warning / error / alert / prompt / transition / ambient
- **category**：ui / alert / gameplay / ambient / feedback / other
- **timbre**：marimba / bell / sine / triangle / square / noise / bandpass / wood / metal / custom
- **contour**：up / down / v-shape / flat / none
- **license**：commercial_safe / royalty_free / any

用词统一能让设计助手的语义检索命中更准。

---

## 5. 设计助手消费链路（下游如何生成音频）

收到 SEDS 后，用一条命令即可整批产出：

```bash
python scripts/synth_seds.py your_design_seds.json --out ./out
```

它会逐条按 `kind` 自动派发到合适的精确合成器（`kind`∈{glide,airflow,bell,struck}
→ glide/气流/钟声引擎；否则 → 木质/玻璃偏音引擎），并输出：

- `out/master/` —— 24-bit WAV 母带（全部条目）
- `out/delivery/` —— `>120ms` 转 OGG(q5)，`≤120ms` 保留 16-bit WAV
- `out/android_raw/` —— 需在前台之外响起的到点类通知音子集（含 `sfx_warning_30 → sfx_warning` 改名约定；仅当有条目命中时生成）

单条派发规则：
1. **精确参数**（有 `pitch`/`envelope`/`duration_ms`/`loudness_lufs`）→ 路由到 `synth_seds.py`（内部 `synth_multitimer` / `synth_expansion`）。
2. **无精确参数但有语义** → `resolve.py "<trigger> <intent>"` 从 18 音库按关键词/标签挑；命中且 `license` 满足 → 直接取用。
3. **两者都不行** → `generate.py` 的 OfflineSyntheticProvider 造占位音兜底。

需要统一响度或非 WAV 格式时，再跑 `audio_post.py`（EBU R128 normalize / 转 ogg/mp3/flac）。

**重要**：模糊的「像 X 的声音」不要走文本生成模型（diffusion 无法确定音名/时序/LUFS）；精确音效一律走参数化合成。

---

## 6. 交付物约定

- 音频产物默认输出到 `specs_output/`，文件名用 `id`（如 `sfx_timer_complete.wav`）。
- 后台常驻音（循环/环境）按平台要求可转 `.ogg` 省包体（提供 ffmpeg 批量转）。
- 全部产物自带 license 标签，便于合规审计。

---

## 7. 完整示例（番茄钟模块，仿真实需求）

### 7.1 JSON
```json
{
  "module": {
    "name": "番茄钟",
    "platform": "mobile",
    "defaults": { "sample_rate": 48000, "channels": "mono", "true_peak_db": -1.0, "format": "wav" }
  },
  "sfx": [
    {
      "id": "sfx_timer_complete",
      "trigger": "25 分钟专注计时结束",
      "intent": "success",
      "category": "feedback",
      "license": "commercial_safe",
      "timbre": "marimba",
      "pitch": "C5→E5→G5",
      "contour": "up",
      "envelope": { "attack_ms": 5, "decay_ms": 110, "sustain_ms": 0, "release_ms": 40 },
      "duration_ms": 1450,
      "loudness_lufs": -16,
      "notes": "三音上行收尾，长尾混响，盲听需与计时开始音区分"
    },
    {
      "id": "sfx_error",
      "trigger": "操作被拒绝 / 非法输入",
      "intent": "error",
      "category": "alert",
      "license": "commercial_safe",
      "timbre": "buzz",
      "pitch": "A3",
      "contour": "flat",
      "envelope": { "attack_ms": 2, "decay_ms": 80, "sustain_ms": 0, "release_ms": 20 },
      "duration_ms": 220,
      "loudness_lufs": -14
    }
  ]
}
```

### 7.2 Markdown
```
| id | trigger | intent | category | license | timbre | pitch | envelope | dur(ms) | LUFS | tp |
| sfx_timer_complete | 25分钟计时结束 | success | feedback | commercial_safe | marimba | C5→E5→G5 | a5 d110 s0 r40 | 1450 | -16 | -1 |
| sfx_error | 操作被拒绝 | error | alert | commercial_safe | buzz | A3 | a2 d80 s0 r20 | 220 | -14 | -1 |
```

开发 agent 产出任一格式即可；设计助手据此生成对应音频文件。
