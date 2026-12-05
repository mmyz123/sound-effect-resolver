# 语义检索与生成的替代方案

本文件记录两个原本"做不了"的能力——**语义检索**（sentence-transformers/HF 被墙）和 **audio diffusion 生成**（audiocraft 在 Py3.14 装不上）——现在的可行替代路线。核心原则：默认零重依赖、可随时删除。

## 1. 语义检索：三级后端，默认零依赖

`scripts/semantic_engine.py` 统一提供 `embed(text) -> 归一化向量`，按优先级自动选后端：

| 后端 | 依赖 | 向量 | 何时用 |
|---|---|---|---|
| `onnx` | onnxruntime + tokenizers（**可选**） | 真句子级语义，384 维 | 需要完整语义召回，模型从 ModelScope 国内镜像下载 |
| `st` | sentence-transformers（旧路径） | 真语义 | 已装过 ST 的环境 |
| `hash` | **无** | 256 维哈希 n-gram + SFX 同义词表 | 默认。中英文意图都能匹配，实测 9/9 命中、3/3 拒绝 |

默认就是 `hash`。它把 26 组领域同义词（click/点击、rain/雨、laser/激光…）注入查询和条目，对"雨声 环境 → rain ambience"这类跨语言意图给出 0.49 相似度，无关项接近 0。所以 `--semantic` 现在**开箱可用**，不再因为 HF 被墙而形同虚设。

```bash
# 看当前用的哪个后端（永远不联网）
python scripts/semantic_engine.py --info

# 构建索引（零依赖，秒级）
python scripts/build_index.py --rebuild-embeddings

# 语义检索现在真的走语义通道
python scripts/resolve.py "a dog barking" --semantic
python scripts/resolve.py "雨声 下雨" --semantic
```

想要更强的句子级语义（可选，约需 22 MB 模型 + onnxruntime）：

```bash
# 1) 从 ModelScope 下载（国内直连，不走 HF）
python scripts/fetch_semantic_model.py

# 2) 安装轻量依赖（不包含 torch，约 40 MB）
py -3.14 -m pip install onnxruntime tokenizers numpy

# 3) 指向模型目录并重建索引
set SFX_ONNX_MODEL=<脚本打印的 out 目录>
python scripts/build_index.py --rebuild-embeddings
```

强制后端：`set SFX_EMBED_BACKEND=hash|onnx|st`。ONNX 模型加载失败会自动回退到 hash，不会让检索中断。

## 2. Diffusion 生成：走国内 API 或确定性 prompt 解析

`audiocraft`（AudioGen/Tango2）在 Py 3.14 因 `spacy` 编译失败装不上，且模型权重托管在 HF。两条替代：

### 2a. 国内直连音效 API（真实录音质感）

`generate.py` 已支持通用 HTTP 连接器，配环境变量即可接入可灵 Kling 音效 API（国内直连，3–10 秒，$0.044/次）：

```bash
set SFX_HTTP_URL=https://api.apimodels.app/v1/audio/generations
set SFX_HTTP_KEY=<你的 API key>
set SFX_HTTP_BODY={"model":"kling-sound-effects","prompt":"{prompt}","duration":{duration}}
set SFX_HTTP_RESPONSE=url
python scripts/get_sfx.py "雨打铁皮屋顶 电影级" --realistic --duration 8
```

也可用 DataEyes 代理端点 `https://studio.dataeyes.ai/kling/v1/audio/text-to-audio`（兼容可灵官方参数，prompt ≤200 字，duration 3–10 秒）。海螺/MiniMax 主要做 TTS，不在音效生成之列。

也可选 ElevenLabs（质感最好、需代理）、Stability AI（Stable Audio v2beta）、芒果灵创/AE互联 CLI 桥接——都已在 `generate.py` 里实现，细节见 `connectors.md`。**没配 key 时明确报错，不静默返回占位音。**

### 2b. 确定性 prompt 解析（不需要模型，我们的独特路线）

自然语言的"材质/空间/情绪"描述可以直接翻译成 SEDS 参数，交给参数化合成器——这正是 diffusion 在 UI/游戏音效上做的事，但我们不做概率采样，结果可复现、可验收。见 `scripts/prompt_to_seds.py` 和 `scripts/alter_audio.py`。

这是"按感觉调"的核心：`<更亮 更短 更柔和>` 这类偏移被映射到频谱重心/时长/包络参数，用 `inspect_audio` 的声学特征做闭环验证。真实录音质感仍走 2a；程序化音色和精确规格走 2b。
