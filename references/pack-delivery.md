# 整包交付：自然语言→SEDS、试听页、一键流水线

一套音效项目的交付不只有"选对文件"，还要回答"这些声音听起来对不对、响度一致不一致、引擎直接能用吗"。本目录三件工具把这个问题收口成三条命令。

## 1) 自然语言 → SEDS 设计文档（`nl_to_seds.py`）

合成链路要求结构化 JSON（音高、音色、包络、响度…），但人和 Agent 通常用口语描述声音。本工具用**确定性启发式**把中英混合的台词解析成合法的 SEDS 文档，无需 LLM、无需网络、同文本必得同结果。

```bash
# 生成设计文档
python scripts/nl_to_seds.py "上升木质三连音 C5 E5 G5 400ms -16LUFS 商用" --out design.json
# 只预览解析结果（--probe 跳过校验，适合调试）
python scripts/nl_to_seds.py "error buzz 150ms 短促" "玻璃铃音 上行 0.8s 混响" --probe
# 直接接合成链
python scripts/synth_seds.py design.json --out out/
```

**能识别什么（双语混合）：**

| 维度 | 示例 | 说明 |
|---|---|---|
| 音高序列 | `C5 E5 G5` / `880Hz` | 顺序保留，`->` 连接 |
| 音色 | 木质/marimba、玻璃/bell、正弦/sine、噪声/noise/buzz | 关键字映射，冲突按先后 |
| 合成方式 | 滑音/glide、气流/airflow、敲击/struck、铃/bell | 决定引擎分支 |
| 走向 | 上行/上升/up、下行/下降/down | 无音名时自动生成音阶 |
| 时长 | `400ms` / `0.8s` / `2秒` / 短/中/长 | 缺省 400ms，无单位词也有映射 |
| 响度 | `-16LUFS` / `-14lufs` / 响亮/柔和 | 缺省 -18 LUFS |
| 意图 | success/error/alert/click/拾取/金币… | 决定 id 与默认音高 |
| 授权 | 商用/commercial_safe、royalty_free | 缺省 commercial_safe |

id 由英文词元生成（`marimba_success_chime`）；纯中文需求回退为 `intent_n`，始终满足 schema 的 `^[a-z][a-z0-9_]*$`。输出的 SEDS 可直接被 `validate_seds.py` 校验、`synth_seds.py` 渲染。

## 2) 离线 HTML 试听页（`html_preview.py`）

交付意味着有人要**听**。纯音频文件看不出全貌；本工具把一个目录的音效变成一页可点听的自包含 HTML：

```bash
python scripts/html_preview.py --dir out/qa_fixed --out preview.html --title "UI Kit"
python scripts/html_preview.py --dir a --dir b --out both.html --data-waveform waves.json
```

- 每行一条音效：真实波形（解码 PCM 降采样成 RMS 包络）+ 48 频段频谱 + 实测 LUFS/时长/质量徽章 + 问题警告
- 波形与频谱**内嵌**在 HTML 里，预览页完全离线，音频走相对路径
- `--data-waveform waves.json` 同时导出逐文件的测量数据（duration/peak/waveform/spectrum/features），供其它工具绘制而不需二次解码
- 深色 UI，零网络依赖，浏览器直接打开

## 3) 一键交付流水线（`orchestrate.py`）

把整条链串成一个确定性工作流：**需求 → 取音 → QA 门禁 → 试听页 → 引擎导出**，输出单一 JSON 报告：

```bash
python scripts/orchestrate.py "ui click confirm" "error buzz" "coin pickup" \
    --preset mobile_ui --out packs/ui --qa --fix --strict --preview \
    --profiles unity,web --target-lufs -18
python scripts/orchestrate.py --seds designs/multi_timer_seds.json \
    --out packs/timers --qa --preview
```

生成的目录结构：

```
packs/ui/
  raw/                  # 每条需求一个音效 + manifest.csv + batch_report.json
  qa_report.json        # 全量审计（含逐文件指标）
  qa_fixed/             # --qa --fix：非破坏修复件（原文件不动）
  preview.html          # --preview：可点听试听页
  waves.json            # --preview：波形/频谱数据
  export/               # --profiles：引擎导出 + export_manifest.csv
  orchestrate_report.json  # 整链报告（steps/needs/qa/profiles/preview）
```

**门禁语义（诚实优先）：**

- `--fix` 把响度离群/真峰过冲/DC 的文件归一化到 `qa_fixed/`，**从不动原文件**
- `--strict` 只对**阻断性问题**（真峰 >-1.0、削波、DC、近静音、响度离群）以 exit 2 失败
- TP 已合规、但因源素材峰值顶格导致响度物理上不达标（crest 受限）的 clip，
  标记为**非阻断的 `LOUDNESS_CAP`** 并在报告里可见——不给"修过了"的错觉，
  也不会让一个好包因为一条"极限值"素材永久被卡
- 修复后的产物会**重新参与审计**（修复≠免检），报告 `remaining` 反映最终状态

## 验证

`scripts/smoke_test.py` 覆盖本节能力：

- `AD1-AD3`：NL 解析音高序列/时长响度/音色推断
- `AD4-AD6`：HTML 预览含波形、相对引用、测量字段
- `AD7`：crest 受限素材被正确判为 `LOUDNESS_CAP` 而非阻断