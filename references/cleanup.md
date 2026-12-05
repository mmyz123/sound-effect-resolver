# 清除与重建指南 (Cleanup & Recovery)

本指南说明如何**彻底、无残留地清除** `sound-effect-resolver` skill 及其相关依赖，
以及在需要恢复增强能力时如何干净地重建。

> 适用环境前置结论（已实测）：
> - 核心能力（关键词/标签检索 + 260 音色程序化目录 + 离线合成兜底 + `SOUND_SPECS`
>   参数化合成 + 声学质检 + 质量评分 + 自然语言偏移 + 批量取音包 + 时间轴拼贴 +
>   SRT/VTT/CSV 时间码导入 + 合规审计 + 元数据写入 + MCP/HTTP 接口 +
>   确定性变体包 + 无缝循环 + 感知去重 + 自动打标签 + 选择反馈 + 引擎导出 +
>   检索基准 + 整包 QA + 多层复合音效 +
>   **零依赖语义检索**）**零外部重依赖**，纯 Python 标准库 + numpy + 可选 ffmpeg。
> - 语义检索现在默认走 `semantic_engine.py` 的哈希后端（无模型、无 HF、开箱可用）。
>   想要真句子级语义时可选装 `onnxruntime tokenizers` 并从 ModelScope 下载 22 MB
>   ONNX 模型（见 `references/semantic-alternatives.md`）；卸载这两个包即回到零依赖。
> - 真实感连接器（ElevenLabs / Stability / 可灵 Kling / Sonilo / 通用 HTTP）只用标准库
>   `urllib`；没有安装任何 Python 包，清除时只需删除 skill 目录并取消相关环境变量。
> - 本地 diffusion 生成（audiocraft / Tango 2）仍因 HF 被墙 + Py3.14 编译失败不可用，
>   已由连接器 + 确定性 prompt 解析（`alter_audio.py` / SEDS）替代，不需要任何重包。
> - 清除时：删除 skill 目录 + 取消 `SFX_*` / `ELEVENLABS_API_KEY` 等环境变量即可；
>   若装过可选 ONNX 依赖，按下文卸载。

---

## 1. 彻底清除步骤

### 1.1 删除 skill 文件（两个目录 + 打包产物）

```cmd
:: 用户级 skill（WorkBuddy 加载处）
rmdir /s /q "%USERPROFILE%\.workbuddy\skills\sound-effect-resolver"

:: 项目级工作目录（含 .skill 包与 SOUND_SPECS 合成产物 specs_output/）
rmdir /s /q "C:\Users\43953\WorkBuddy\2026-11-09-19-46-10\sound-effect-resolver"

:: 可选：若曾成功下载过模型权重，清掉 HF 缓存
rmdir /s /q "%USERPROFILE%\.cache\huggingface"
```

PowerShell 等价写法：

```powershell
Remove-Item -Recurse -Force "$env:USERPROFILE\.workbuddy\skills\sound-effect-resolver"
Remove-Item -Recurse -Force "C:\Users\43953\WorkBuddy\2026-11-09-19-46-10\sound-effect-resolver"
Remove-Item -Recurse -Force "$env:USERPROFILE\.cache\huggingface"
```

> 注意：只删 `sound-effect-resolver` 子目录，不要删 `2026-11-09-19-46-10` 整个项目根
> （里面可能有其他会话产物）。运行期生成的 `library/bank_cache/`、
> `library/feedback.json`、`models/embed/` 与各输出目录的 `.synth_cache.json`
> 都在 skill 目录内部，随目录一起删除即可，不产生外部残留。

### 1.2 卸载 Python 依赖（仅本 skill 新增的包）

以下包是为本 skill 的增强通道**新装**的，**非**当前 Python 基础环境原有。
基础包（pydantic / rich / sympy / networkx / jinja2 / numpy / typing_extensions / tqdm /
click / pyyaml / colorama / anyio / idna / h11 / MarkupSafe / setuptools / shellingham /
annotated-doc / annotated-types / pydantic-core / typing-inspection / markdown-it-py /
pygments / mdurl 等）**请勿卸载**——它们是其他工具共用的。

```cmd
python -m pip uninstall -y sentence-transformers transformers torch sentencepiece num2words scipy scikit-learn hf-xet httpx2 httpcore2 typer safetensors tokenizers huggingface-hub filelock fsspec regex cloudpickle joblib narwhals threadpoolctl mpmath av einops julius flashy hydra-core hydra_colorlog
```

若曾按 `semantic-alternatives.md` 装过可选 ONNX 升级，再卸载：

```cmd
python -m pip uninstall -y onnxruntime onnxruntime-common coloredlogs flatbuffers
```

并删除下载的 `models/embed/` 目录与 `SFX_ONNX_MODEL` / `SFX_EMBED_BACKEND` 环境变量。默认哈希后端不依赖它们，删除后语义检索仍可用。

若曾设置过连接器环境变量，取消即可（仅当前会话/用户环境，无文件残留）：

```bash
unset ELEVENLABS_API_KEY STABILITY_API_KEY SONILO_API_KEY SFX_HTTP_URL \
      SFX_HTTP_KEY SFX_HTTP_MODE SFX_HTTP_BODY SFX_HTTP_RESPONSE \
      SFX_HTTP_URL_FIELD SFX_HTTP_OUT_EXT MGLC_CMD CONNECTOR_CMD
```

> 安全提示：卸载前先 `python -m pip check` 确认这些包没有被您主环境的其他项目依赖。
> 若有其他工具依赖其中某个包，从列表里剔除即可。

完成 1.1 + 1.2 后，本 skill 及其相关依赖**零残留**。

---

## 2. 将来恢复增强能力（如需）

仅在**网络可访问 HuggingFace** 的环境下进行，且**推荐用 venv 隔离**，避免再次污染主环境：

```cmd
:: 1) 在 skill 目录内建隔离 venv
cd "%USERPROFILE%\.workbuddy\skills\sound-effect-resolver"
py -3.14 -m venv .venv
.venv\Scripts\activate

:: 2) 仅在该 venv 内装增强依赖
pip install sentence-transformers            :: 语义检索
:: 生成通道二选一：
pip install audiocraft --no-deps && pip install torch torchaudio av einops julius flashy hydra-core sentencepiece num2words
::   或 tango2-full 方案（declare-lab/tango2-full，走 transformers 原生 pipeline）

:: 3) 首次使用需联网拉模型权重：
python scripts/build_index.py               :: 语义检索向量
```

venv 隔离后，"清除"只需删整个 skill 目录（含 `.venv`），主环境始终干净。

---

## 3. 能力边界速查

| 能力 | 依赖 | 当前可用 |
|---|---|---|
| 关键词/标签检索 | 无 | ✅ |
| 选择反馈重排 (`scripts/feedback.py`, `library/feedback.json`) | 标准库 | ✅ |
| 确定性变体包 (`scripts/variation.py`) | ffmpeg + 标准库 | ✅ |
| 无缝循环 (`scripts/loopify.py`) | ffmpeg + 标准库 | ✅ |
| 感知去重 (`scripts/dedupe.py`) | ffmpeg + 标准库 | ✅ |
| 自动打标签入库 (`scripts/auto_tag.py`) | ffmpeg + 标准库 | ✅ |
| 引擎导出 (`scripts/export_profiles.py`) | ffmpeg + 标准库 | ✅ |
| 检索基准 (`scripts/benchmark.py`) | 标准库 | ✅ |
| 整包 QA / 非破坏修复 (`scripts/pack_qa.py`) | ffmpeg + 标准库 | ✅ |
| 多层复合音效 (`scripts/layer_stack.py`) | ffmpeg + 标准库 | ✅ |
| 260 音色程序化目录 (`scripts/procedural_bank.py`) | 无 | ✅ |
| 语义检索 (`--semantic`, 哈希后端) | 无 | ✅ |
| 质量评分 / 最佳优选 (`inspect_audio pick`) | ffmpeg + 标准库 | ✅ |
| 自然语言偏移 (`scripts/alter_audio.py`) | ffmpeg + 标准库 | ✅ |
| SRT/VTT/CSV 时间码导入 (`scripts/compose.py`) | numpy + 标准库 | ✅ |
| 批量取音包 / 场景预设 (`scripts/batch_resolve.py`) | 标准库 | ✅ |
| 自然语言→SEDS 设计 (`scripts/nl_to_seds.py`) | 标准库 | ✅ |
| 离线 HTML 试听页 (`scripts/html_preview.py`) | ffmpeg + 标准库 | ✅ |
| 一键交付流水线 (`scripts/orchestrate.py`) | 标准库 | ✅ |
| 程序化音效族 (`scripts/sfx_family.py`) | 标准库 | ✅ |
| 传输质感模拟 (`scripts/transmit.py`) | ffmpeg + 标准库 | ✅ |
| 声学聚类整理 (`scripts/cluster_sounds.py`) | ffmpeg + 标准库 | ✅ |
| 频谱/波形图导出 (`scripts/spectrogram.py`) | ffmpeg + 标准库 | ✅ |
| 时间轴拼贴 (`scripts/compose.py`) | numpy + 可选 ffmpeg | ✅ |
| 交付合规审计 (`scripts/license_audit.py`) | 标准库 + 可选 ffprobe | ✅ |
| 元数据写入 (`scripts/audio_post.py tag`) | ffmpeg | ✅ |
| SEDS 增量重渲染 (`scripts/synth_seds.py --incremental`) | numpy | ✅ |
| 离线合成兜底 | numpy + ffmpeg | ✅ |
| 声学质检 / A-B 对比 (`scripts/inspect_audio.py`) | ffmpeg + 标准库 | ✅ |
| MCP / HTTP API (`scripts/mcp_server.py`) | 标准库 | ✅ |
| 真实感连接器 | 标准库 urllib + 服务商密钥 | ✅（需配置） |
| `SOUND_SPECS` 参数化合成 (`scripts/synth_specs.py`) | numpy | ✅ |
| 语义检索 ONNX 升级 (可选) | onnxruntime + tokenizers + ModelScope 模型 | ✅ 需装可选包 |
| 本地 diffusion 生成 (audiocraft / Tango 2) | torch + HF 权重 | ❌ HF 墙；已由连接器替代 |
