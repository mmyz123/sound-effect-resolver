#!/usr/bin/env python3
"""Conversational front-end: resolve a sound effect by requirement, deliver a file.

This is the "Agent picks a sound by intent" entry point. Given a free-text
requirement it runs the same library-first / generate-on-miss logic as
`resolve.py`, then copies the resulting WAV into a target directory so the caller
can drop it straight into a project. The curated library is NOT grown by default
(pass --write-back if you want synthesized clips cached for reuse).

Examples:
  python get_sfx.py "ui confirm click"
  python get_sfx.py "explosion boom" --commercial --duration 2
  python get_sfx.py "rain ambience" --out-dir assets/sfx
  python get_sfx.py "dog bark" --provider offline --out-dir ./sfx

Output (JSON to stdout, plus the file on disk):
  {
    "query": "...", "source": "library|generated", "license": "...",
    "provider": "...", "delivered_to": "/abs/path.wav",
    "note": "..."
  }
"""

import argparse
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resolve as R  # noqa: E402

PROVIDER_CHOICES = ["auto", "audiogen", "elevenlabs", "sonilo", "stability",
                    "http", "connector-http", "mglc", "connector", "offline"]


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:60] or "sfx"


def main():
    ap = argparse.ArgumentParser(
        description="Resolve a sound effect by requirement and deliver a WAV file.")
    ap.add_argument("query", help="Free-text requirement, e.g. 'ui confirm click'")
    ap.add_argument("--out-dir", default="./sfx",
                    help="Directory to write the delivered WAV into (default ./sfx)")
    ap.add_argument("--commercial", action="store_true",
                    help="Enforce the commercial-safe license gate")
    ap.add_argument("--duration", type=float, default=5.0,
                    help="Generation duration in seconds (used on miss)")
    ap.add_argument("--sr", type=int, default=22050,
                    help="Output sample rate in Hz (offline synth only)")
    ap.add_argument("--loudness", type=float, default=1.0,
                    help="Synthesis gain 0.0-2.0 (offline synth only)")
    ap.add_argument("--provider", default="auto", choices=PROVIDER_CHOICES,
                    help="Force a generation provider (only used on miss)")
    ap.add_argument("--semantic", action="store_true",
                    help="Use semantic (embedding) matching")
    ap.add_argument("--write-back", action="store_true",
                    help="Cache synthesized clips back into the library for reuse")
    ap.add_argument("--library", default=R.DEFAULT_LIBRARY,
                    help="Path to library/index.json")
    ap.add_argument("--no-bank", action="store_true",
                    help="Skip the procedural design bank on library miss")
    ap.add_argument("--realistic", action="store_true",
                    help="Require a real-world recording; route to a configured API/connector")
    ap.add_argument("--no-realistic", action="store_true",
                    help="Disable automatic realistic-cue detection")
    args = ap.parse_args()

    try:
        res = R.resolve(
            args.query, args.library, commercial=args.commercial,
            duration=args.duration, output=None, provider=args.provider,
            no_write_back=not args.write_back, semantic=args.semantic,
            rebuild_embeddings=False, sr=args.sr, loudness=args.loudness,
            use_bank=not args.no_bank,
            realistic=args.realistic or
            (R.needs_realistic(args.query) and not args.no_realistic),
        )
    except Exception as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        sys.exit(1)

    src = res.get("path", "")
    if not src or not os.path.exists(src):
        missing = ("Library entry '{0}' has no audio file on disk. Run "
                   "`python scripts/download_samples.py` (or --manifest/--ingest "
                   "with CC0 sources) to populate the library, or retry with a "
                   "generative provider.".format(res.get("id")))
        print(json.dumps({"error": missing, "source": res.get("source")},
                         ensure_ascii=False))
        sys.exit(1)

    os.makedirs(args.out_dir, exist_ok=True)
    dest = os.path.join(args.out_dir, _slug(args.query) + ".wav")
    if os.path.exists(dest):
        import hashlib
        key = hashlib.sha256(args.query.encode("utf-8")).hexdigest()[:6]
        dest = os.path.join(args.out_dir, _slug(args.query) + "_" + key + ".wav")
    shutil.copy(src, dest)

    note = ("Library clip — reuse freely per its license."
            if res.get("source") == "library"
            else ("Procedural bank clip — deterministic and commercial-safe."
                  if res.get("source") == "bank"
                  else ("Synthesized clip (non-commercial placeholder until replaced "
                  "with a CC0/curated source via download_samples --manifest/--ingest)."
                  if res.get("license") == "non_commercial"
                  else "Generated clip — check the provider license before shipping.")))
    summary = {
        "query": args.query,
        "source": res.get("source"),
        "license": res.get("license"),
        "provider": res.get("provider"),
        "score": res.get("score"),
        "delivered_to": os.path.abspath(dest),
        "note": note,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
