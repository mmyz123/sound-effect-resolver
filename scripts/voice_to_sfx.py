#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn a spoken-style requirement into generated audio via existing providers.

This adds a prompt-writing layer on top of generate.get_provider(); it does not
install a model or add a dependency. With `--realistic` it requires a
configured connector/API and fails loudly with setup instructions otherwise,
matching the rest of the skill's "no fake realism" rule.

  python scripts/voice_to_sfx.py "rain on a metal roof" --out rain.wav --realistic
  python scripts/voice_to_sfx.py "低沉的金属撞击" --out hit.wav --duration 2
  python scripts/voice_to_sfx.py --batch lines.txt --out-dir ./generated
"""

import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import generate as G  # noqa: E402
import i18n_intents as I18N  # noqa: E402


def build_prompt(text, style=None, duration=5.0):
    canonical = I18N.map_query(text, include_original=True)
    core = canonical["expanded"] or text
    parts = ["sound effect", "single isolated event" if duration <= 3 else "continuous ambience",
             core]
    if style:
        parts.append(style)
    return " , ".join(parts), canonical


def needs_connector():
    chosen, env = G.available_realistic_provider()
    return chosen, env


def generate_one(text, out, duration=5.0, commercial=False, style=None,
                 realistic=False, provider_name="auto"):
    prompt, canonical = build_prompt(text, style, duration)
    chosen, env = needs_connector()
    if realistic and chosen is None:
        return {"ok": False, "error": "REALISTIC_PROVIDER_NOT_CONFIGURED",
                "prompt": prompt, "input": text,
                "hint": "set SFX_HTTP_URL / MGLC_CMD / CONNECTOR_CMD / "
                        "ELEVENLABS_API_KEY, or drop --realistic for offline "
                        "procedural synthesis", "language": canonical["detected_language"]}
    name = provider_name
    if realistic and name == "auto":
        name = chosen
    provider = G.get_provider(name, commercial=commercial)
    paths = provider.generate(prompt, duration=duration, samples=1)
    if not paths or not os.path.exists(paths[0]):
        return {"ok": False, "error": "PROVIDER_RETURNED_NO_FILE",
                "prompt": prompt, "input": text}
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    if os.path.abspath(paths[0]) != os.path.abspath(out):
        shutil.copyfile(paths[0], out)
    return {"ok": True, "input": text, "prompt": prompt, "output": os.path.abspath(out),
            "provider": name, "realistic_connector": chosen,
            "language": canonical["detected_language"],
            "license": getattr(provider, "license", "unknown"),
            "note": "realistic" if realistic else "provider output; audition before delivery"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("texts", nargs="*")
    ap.add_argument("--out")
    ap.add_argument("--out-dir")
    ap.add_argument("--batch")
    ap.add_argument("--duration", type=float, default=5.0)
    ap.add_argument("--commercial", action="store_true")
    ap.add_argument("--realistic", action="store_true")
    ap.add_argument("--style")
    ap.add_argument("--provider", default="auto")
    a = ap.parse_args(argv)
    texts = list(a.texts)
    if a.batch:
        with open(a.batch, encoding="utf-8") as f:
            texts += [l.strip() for l in f if l.strip() and not l.startswith("#")]
    if not texts:
        ap.error("provide text or --batch FILE")
    if len(texts) == 1 and a.out:
        rep = generate_one(texts[0], a.out, a.duration, a.commercial,
                           a.style, a.realistic, a.provider)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0 if rep["ok"] else 2
    if not a.out_dir:
        ap.error("multiple texts need --out-dir")
    os.makedirs(a.out_dir, exist_ok=True)
    rows = []
    for i, text in enumerate(texts):
        dst = os.path.join(a.out_dir, "voice_%03d.wav" % i)
        rows.append(generate_one(text, dst, a.duration, a.commercial,
                                 a.style, a.realistic, a.provider))
    rep = {"count": len(rows), "ok": sum(1 for r in rows if r["ok"]),
           "rows": rows, "out_dir": os.path.abspath(a.out_dir)}
    with open(os.path.join(a.out_dir, "voice_report.json"), "w",
              encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: rep[k] for k in ("count", "ok", "out_dir")},
                     ensure_ascii=False, indent=2))
    return 0 if rep["ok"] == len(rows) else 2


if __name__ == "__main__":
    sys.exit(main())
