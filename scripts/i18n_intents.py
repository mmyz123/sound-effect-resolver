#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Map multilingual sound requests to canonical English/Chinese intents.

The library's matcher is strong in English and Chinese. This dictionary adds
Japanese, Korean, Spanish, French and German entry points without a translation
API: it rewrites recognized terms and keeps the original text as a fallback.

  python scripts/i18n_intents.py "クリック音が欲しい"
  python scripts/i18n_intents.py "sonido de campana" --json
  python scripts/i18n_intents.py --batch queries.txt --out mapped.json
"""

import argparse
import json
import sys

# canonical intent -> {language: [surface forms]}
DICT = {
    "ui click": {"ja": ["クリック", "クリック音"], "ko": ["클릭"],
                 "es": ["clic", "clic de interfaz"], "fr": ["clic"],
                 "de": ["klick", "button klick"]},
    "error buzz": {"ja": ["エラー音", "エラー"], "ko": ["오류 소리", "에러"],
                   "es": ["error", "zumbido de error"], "fr": ["erreur"],
                   "de": ["fehler", "fehlerton"]},
    "notification chime": {"ja": ["通知音", "お知らせ"], "ko": ["알림 소리"],
                           "es": ["notificación", "aviso"], "fr": ["notification"],
                           "de": ["benachrichtigung"]},
    "explosion": {"ja": ["爆発音", "爆発"], "ko": ["폭발"],
                  "es": ["explosión"], "fr": ["explosion"], "de": ["explosion"]},
    "footstep": {"ja": ["足音", "歩く音"], "ko": ["발소리"],
                 "es": ["pasos"], "fr": ["pas"], "de": ["schritte"]},
    "rain ambience": {"ja": ["雨音", "雨"], "ko": ["빗소리"],
                      "es": ["lluvia"], "fr": ["pluie"], "de": ["regen"]},
    "wind ambience": {"ja": ["風音", "風"], "ko": ["바람 소리"],
                      "es": ["viento"], "fr": ["vent"], "de": ["wind"]},
    "fire crackle": {"ja": ["焚き火", "火の音"], "ko": ["불 소리"],
                     "es": ["fuego"], "fr": ["feu"], "de": ["feuer"]},
    "bell chime": {"ja": ["鈴の音", "ベル"], "ko": ["종소리"],
                   "es": ["campana"], "fr": ["cloche"], "de": ["glocke"]},
    "door open": {"ja": ["ドアの音", "扉"], "ko": ["문 소리"],
                  "es": ["puerta"], "fr": ["porte"], "de": ["tür"]},
    "whoosh transition": {"ja": ["効果音 移動", "シュッ"], "ko": ["휘잉"],
                          "es": ["quien"], "fr": ["whoosh"], "de": ["whoosh"]},
    "metal impact": {"ja": ["金属音", "金属の衝突"], "ko": ["금속 소리"],
                     "es": ["metal"], "fr": ["métal"], "de": ["metall"]},
    "ocean waves": {"ja": ["波の音", "海"], "ko": ["파도 소리"],
                    "es": ["olas"], "fr": ["vagues"], "de": ["wellen"]},
    "typing keyboard": {"ja": ["キーボード", "タイピング"], "ko": ["타이핑"],
                        "es": ["teclado"], "fr": ["clavier"], "de": ["tastatur"]},
}


def detect(text):
    low = text.lower()
    scores = {}
    for lang, forms in (("ja", ["クリック", "エラー", "音", "雨", "風", "鈴"]),
                        ("ko", ["소리", "클릭", "빗", "발"]),
                        ("es", [" de ", " el ", " sonido"]),
                        ("fr", [" le ", " la ", " son "]),
                        ("de", [" und ", " das ", " ton "])):
        scores[lang] = sum(1 for f in forms if f in low)
    best = max(scores, key=scores.get)
    return best if scores[best] else "unknown"


def map_query(text, include_original=True):
    lang = detect(text)
    low = text.lower()
    hits = []
    for intent, forms in DICT.items():
        for w in forms.get(lang, []):
            if w.lower() in low:
                hits.append((intent, w))
                break
    canonical = " ".join(dict.fromkeys(i for i, _ in hits))
    expanded = canonical + (" " + text if include_original and text else "")
    return {"input": text, "detected_language": lang,
            "canonical": canonical.strip(), "expanded": expanded.strip(),
            "matches": [{"intent": i, "surface": w} for i, w in hits],
            "fallback": not bool(hits)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("texts", nargs="*")
    ap.add_argument("--batch")
    ap.add_argument("--out")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    texts = list(a.texts)
    if a.batch:
        with open(a.batch, encoding="utf-8") as f:
            texts += [line.strip() for line in f
                      if line.strip() and not line.startswith("#")]
    if not texts:
        ap.error("provide a query or --batch FILE")
    results = [map_query(t) for t in texts]
    doc = {"count": len(results), "results": results}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        print(json.dumps({"written": a.out, "count": len(results)},
                         ensure_ascii=False, indent=2))
        return 0
    if a.json or len(results) > 1:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        r = results[0]
        print("%s -> %s (lang=%s)" % (r["input"], r["canonical"] or r["input"],
                                      r["detected_language"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
