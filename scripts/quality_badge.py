#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render a self-contained SVG quality badge for a sound pack.

Drop it in a README or CI summary: one glance shows score, LUFS drift, masking
risk and licensing status. No network, no fonts, no JS — a single SVG file.

  python scripts/quality_badge.py --score 87 --lufs-drift 0.4 --masking 0 \
      --license-pass 12 --license-total 12 --out badge.svg

  python scripts/quality_badge.py --scorecard report.json --out badge.svg
"""

import argparse
import json
import os

GREEN = "#2e7d32"
AMBER = "#b8860b"
RED = "#b3261e"
BLUE = "#1565c0"


def _color(score):
    return GREEN if score >= 85 else AMBER if score >= 65 else RED


def render(score=0, lufs_drift=None, masking=None, license_pass=None,
           license_total=None, title="SFX PACK"):
    w, h = 320, 92
    rows = [("QUALITY", "%d/100" % int(score), _color(score))]
    if lufs_drift is not None:
        d = abs(float(lufs_drift))
        rows.append(("LUFS DRIFT", "%+.2f dB" % float(lufs_drift),
                     GREEN if d <= 1.0 else AMBER if d <= 2.0 else RED))
    if masking is not None:
        m = int(masking)
        rows.append(("MASKING", str(m), GREEN if m == 0 else AMBER))
    if license_pass is not None and license_total is not None:
        ok, tot = int(license_pass), int(license_total)
        rows.append(("LICENSE", "%d/%d" % (ok, tot), GREEN if ok == tot else RED))
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" role="img" aria-label="sound pack quality badge">'
             % (w, h, w, h),
             '<rect width="%d" height="%d" rx="10" fill="#101418"/>' % (w, h),
             '<text x="14" y="24" fill="#9aa4b2" font-family="monospace" '
             'font-size="11" letter-spacing="1.5">%s</text>' % title]
    y = 46
    for label, value, color in rows[:4]:
        parts.append('<rect x="14" y="%d" width="8" height="8" rx="2" fill="%s"/>'
                     % (y - 8, color))
        parts.append('<text x="30" y="%d" fill="#e6edf3" font-family="monospace" '
                     'font-size="12">%s</text>' % (y, label))
        parts.append('<text x="%d" y="%d" fill="%s" font-family="monospace" '
                     'font-size="12" font-weight="bold" text-anchor="end">%s</text>'
                     % (w - 14, y, color, value))
        y += 17
    parts.append('</svg>')
    return "\n".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--score", type=float, default=0)
    ap.add_argument("--lufs-drift")
    ap.add_argument("--masking")
    ap.add_argument("--license-pass")
    ap.add_argument("--license-total")
    ap.add_argument("--title", default="SFX PACK")
    ap.add_argument("--scorecard", help="JSON from scorecard.py")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.scorecard:
        with open(a.scorecard, encoding="utf-8") as fh:
            sc = json.load(fh)
        a.score = sc.get("score", a.score)
    svg = render(a.score, a.lufs_drift, a.masking,
                 a.license_pass, a.license_total, a.title)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print(json.dumps({"ok": True, "file": os.path.abspath(a.out),
                      "score": a.score, "bytes": len(svg)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
