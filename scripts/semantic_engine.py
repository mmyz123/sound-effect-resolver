"""Unified text embedding with three backends, no hard dependency on HuggingFace.

Priority:
  1. onnx  - ONNX Runtime + a locally downloaded model dir (ModelScope mirror).
             Real semantic vectors, CPU-only, ~22 MB quantized model.
  2. st    - sentence-transformers, if it happens to be installed.
  3. hash  - pure-Python hashed n-gram embedding with a small SFX synonym
             table. Zero dependencies, always available. Lower quality than
             ONNX but far better than raw lexical matching for this domain.

The active backend is chosen at first use and cached. Set SFX_EMBED_BACKEND to
force one (``auto|onnx|st|hash``). ``SFX_ONNX_MODEL`` points at a local dir
containing model.onnx + tokenizer.json (see references/semantic-alternatives.md).

Every embed() result is L2-normalized so a plain dot product is cosine.
"""

import hashlib
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

DIM = 256
_BACKEND = None
_ONNX = None  # (session, tokenizer)
_ST = None


# Domain synonyms. Each group is expanded into every member so that a query
# and a library entry share tokens even when worded differently.
SYNONYMS = {
    "click": "click tap tick press push 按键 点击 咔哒 轻点",
    "confirm": "confirm ok yes success accept 确认 确定 成功 完成",
    "cancel": "cancel back dismiss 取消 返回 关闭",
    "error": "error fail wrong buzz invalid 错误 失败 报错 提示音",
    "alert": "alert warning alarm notify 警报 警告 提醒 通知",
    "chime": "chime bell ding ring 铃声 提示音 钟声 叮",
    "whoosh": "whoosh swoosh sweep transition 转场 扫过 嗖 风声",
    "impact": "impact hit bang slam crash 撞击 打击 砰 重击",
    "explosion": "explosion boom blast 爆炸 爆破 轰",
    "rain": "rain drizzle shower 雨 雨声 下雨",
    "wind": "wind breeze gust 风 风声 大风",
    "fire": "fire crackle flame 火 火焰 燃烧 噼啪",
    "water": "water stream river ocean wave 水 水声 溪流 海浪 波浪",
    "footstep": "footstep step walk run 脚步 走路 跑步 踩",
    "ui": "ui interface button menu 界面 按钮 菜单 交互",
    "game": "game arcade retro 8bit 游戏 街机 复古",
    "laser": "laser zap beam scifi 激光 光束 科幻",
    "engine": "engine motor car vehicle 引擎 发动机 汽车 交通工具",
    "gun": "gun shot firearm battle 枪 枪声 射击 战斗",
    "dog": "dog bark woof puppy 狗 狗叫 犬 吠 汪",
    "cat": "cat meow kitten purr 猫 猫叫 喵 咪",
    "voice": "voice speech speak human 人声 语音 说话",
    "quiet": "quiet soft subtle gentle 轻柔 柔和 轻微",
    "loud": "loud strong harsh 响亮 强烈 刺耳",
    "bright": "bright crisp sharp 明亮 清脆 尖锐",
    "dark": "dark deep low muffled 低沉 沉闷 暗",
    "short": "short brief tiny 短 短暂",
    "long": "long sustained extended 长 持续 延长",
}
# Generic scene words shared by many entries; down-weight so they can't make
# unrelated family members (rain vs wind) look nearly identical.
STOP_WORDS = {"ambient", "ambience", "environment", "loop", "background",
              "环境", "背景", "sound", "音效", "声音", "nature", "自然"}
_TOKEN_CACHE = {}


def _expand(text):
    """Add synonyms into the text so both sides share a vocabulary."""
    low = text.lower()
    extra = []
    for key, words in SYNONYMS.items():
        for w in words.split():
            # Only expand when a group member is actually present.
            if len(w) >= 2 and w in low:
                extra.append(words)
                break
    return low + " " + " ".join(extra)


def _hash_tokens(text):
    """Character bigrams (CJK) + word tokens (ASCII) -> {token: weight}."""
    txt = _expand(text)
    out = {}
    # ASCII words
    for w in re.findall(r"[a-z0-9_]+", txt):
        if w in STOP_WORDS:
            continue
        if len(w) >= 2:
            out[w] = out.get(w, 0.0) + 1.0
        if len(w) >= 5:  # sub-word signal for compounds
            for i in range(len(w) - 2):
                out[w[i:i + 3]] = out.get(w[i:i + 3], 0.0) + 0.35
    # CJK: unigrams + bigrams (no whitespace tokenization needed)
    cjk = re.findall(r"[\u4e00-\u9fff]+", txt)
    for run in cjk:
        for ch in run:
            if ch in STOP_WORDS:
                continue
            out[ch] = out.get(ch, 0.0) + 0.6
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg in STOP_WORDS:
                continue
            out[bg] = out.get(bg, 0.0) + 1.0
    return out


def _hash_embed(text):
    toks = _hash_tokens(text)
    vec = [0.0] * DIM
    for tok, w in toks.items():
        h = int(hashlib.sha256(tok.encode("utf-8")).hexdigest()[:16], 16)
        idx = h % DIM
        # sign from a different slice so collisions partially cancel
        sign = 1.0 if (h >> 32) & 1 else -1.0
        vec[idx] += sign * w * (1.0 + math.log(1.0 + w))
    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 0:
        vec = [x / norm for x in vec]
    return vec


def _try_onnx():
    global _ONNX
    if _ONNX is not None:
        return _ONNX is not False
    model_dir = os.environ.get("SFX_ONNX_MODEL", "")
    if not model_dir or not os.path.isdir(model_dir):
        _ONNX = False
        return False
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError:
        _ONNX = False
        return False
    model_path = os.path.join(model_dir, "model.onnx")
    tok_path = os.path.join(model_dir, "tokenizer.json")
    if not (os.path.exists(model_path) and os.path.exists(tok_path)):
        _ONNX = False
        return False
    try:
        tok = Tokenizer.from_file(tok_path)
        tok.enable_truncation(max_length=128)
        tok.enable_padding(pad_id=0, pad_token="")
        sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        _ONNX = (sess, tok)
        return True
    except Exception:
        _ONNX = False
        return False


def _onnx_embed(text):
    import numpy as np
    sess, tok = _ONNX
    enc = tok.encode(text)
    names = {i.name for i in sess.get_inputs()}
    feeds = {
        "input_ids": np.asarray([enc.ids], dtype=np.int64),
        "attention_mask": np.asarray([enc.attention_mask], dtype=np.int64),
    }
    if "token_type_ids" in names:
        feeds["token_type_ids"] = np.asarray([enc.type_ids], dtype=np.int64)
    hidden = sess.run(None, feeds)[0][0]
    mask = feeds["attention_mask"].astype(np.float32)[..., None]
    vec = (hidden * mask).sum(axis=0) / np.clip(mask.sum(axis=0), 1e-9, None)
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec = vec / norm
    return vec.tolist()


def _try_st():
    global _ST
    if _ST is not None:
        return _ST is not False
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        _ST = False
        return False
    name = os.environ.get("SFX_ST_MODEL", "all-MiniLM-L6-v2")
    try:
        _ST = SentenceTransformer(name)
        return True
    except Exception:
        _ST = False
        return False


def backend():
    """Return the active backend name (auto-detected once)."""
    global _BACKEND
    if _BACKEND is not None:
        return _BACKEND
    forced = os.environ.get("SFX_EMBED_BACKEND", "auto").lower()
    if forced == "onnx":
        _BACKEND = "onnx" if _try_onnx() else "hash"
    elif forced == "st":
        _BACKEND = "st" if _try_st() else "hash"
    elif forced == "hash":
        _BACKEND = "hash"
    else:
        if _try_onnx():
            _BACKEND = "onnx"
        elif _try_st():
            _BACKEND = "st"
        else:
            _BACKEND = "hash"
    return _BACKEND


def embed(text):
    """Return an L2-normalized embedding vector for *text*."""
    b = backend()
    if b == "onnx":
        try:
            return _onnx_embed(text)
        except Exception:
            # A broken model must not take down resolution; fall back.
            global _BACKEND
            _BACKEND = "hash"
            return _hash_embed(text)
    if b == "st":
        try:
            return _ST.encode(text, normalize_embeddings=True).tolist()
        except Exception:
            _BACKEND = "hash"
            return _hash_embed(text)
    return _hash_embed(text)


def dim():
    return len(embed("probe"))


def info():
    return {
        "backend": backend(),
        "dim": dim(),
        "onnx_model": os.environ.get("SFX_ONNX_MODEL", ""),
        "note": {
            "onnx": "Real semantic vectors, CPU-only. Model from ModelScope mirror.",
            "st": "sentence-transformers (legacy path).",
            "hash": "Zero-dependency hashed n-grams + SFX synonyms; no model download.",
        }[backend()],
    }


def main(argv=None):
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Text embedding backend info / probe")
    ap.add_argument("--info", action="store_true", help="print backend info as JSON")
    ap.add_argument("texts", nargs="*", help="texts to embed (with --info only prints dims)")
    args = ap.parse_args(argv)
    if args.info or not args.texts:
        print(json.dumps(info(), ensure_ascii=False, indent=2))
    else:
        for t in args.texts:
            v = embed(t)
            print(json.dumps({"text": t, "dim": len(v), "head": v[:5]},
                             ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
