"""Download an ONNX text-embedding model from ModelScope (domestic mirror).

No HuggingFace access, no torch. Optional upgrade for `semantic_engine.py`:
without it the resolver uses the zero-dependency hash backend, which already
works for this domain. With it you get full sentence-level semantic recall.

Usage:
  python scripts/fetch_semantic_model.py                    # recommended multilingual model
  python scripts/fetch_semantic_model.py --model Maiteka/bge-small-zh-v1.5-onnx
  python scripts/fetch_semantic_model.py --out ./models/embed

Then point the resolver at it:
  set SFX_ONNX_MODEL=<out dir>          (Windows cmd)
  $env:SFX_ONNX_MODEL = "<out dir>"     (PowerShell)
  export SFX_ONNX_MODEL=<out dir>       (bash)
  python scripts/build_index.py --rebuild-embeddings
  python scripts/resolve.py "雨中漫步" --semantic

Requirements for the ONNX path (optional, NOT installed by default):
  pip install onnxruntime tokenizers numpy
If these are missing, semantic_engine falls back to the hash backend silently.
"""

import argparse
import json
import os
import sys
import urllib.request

MODELS = {
    # Apache-2.0, 384-dim, ~22 MB quantized. Cross-lingual enough for our
    # short UI/game tags; pairs with 1_Pooling/config.json mean pooling.
    "default": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    # MIT, Chinese-optimized, ~119 MB. Good when all scene tags are Chinese.
    "zh": "Maiteka/bge-small-zh-v1.5-onnx",
}

# ModelScope's resolve endpoint works from mainland China without a proxy.
MS_RESOLVE = "https://www.modelscope.cn/api/v1/models/{model}/repo?Revision=master&FilePath={path}"


def _download(model, path, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    url = MS_RESOLVE.format(model=model, path=path)
    print("  downloading %s -> %s" % (path, dest))
    req = urllib.request.Request(url, headers={"User-Agent": "sfx-resolver/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return dest


def fetch(model, out):
    os.makedirs(out, exist_ok=True)
    # Try the known files on ModelScope. Each model repo lays these out at root
    # or under model/; probe both.
    wanted = {"model.onnx": None, "tokenizer.json": None}
    for fname in wanted:
        for prefix in ("", "model/"):
            try:
                wanted[fname] = _download(model, prefix + fname,
                                          os.path.join(out, fname))
                break
            except Exception as e:
                print("    %s%s failed: %s" % (prefix, fname, str(e)[:80]))
    missing = [k for k, v in wanted.items() if not v]
    if missing:
        print("Missing required files: %s" % ", ".join(missing), file=sys.stderr)
        print("Try a different --model id on ModelScope.", file=sys.stderr)
        return 1
    manifest = {"model": model, "source": "modelscope", "files": wanted}
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print("OK: model ready at %s" % out)
    print("    set SFX_ONNX_MODEL=%s" % out)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=MODELS["default"],
                    help="ModelScope model id (default: %s)" % MODELS["default"])
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "models", "embed"))
    args = ap.parse_args(argv)
    return fetch(args.model, os.path.abspath(args.out))


if __name__ == "__main__":
    sys.exit(main())
