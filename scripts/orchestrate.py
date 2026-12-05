#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command sound-pack delivery pipeline.

Composes the existing stages into a single deterministic workflow:

    needs (queries / preset / SEDS design)
      -> batch_resolve (library-first, then procedural bank, then generation)
      -> pack_qa gate (loudness/peak/DC/sr consistency; optional repair)
      -> html_preview (offline audition page with waveforms)
      -> export_profiles (optional engine/naming targets)

Typical usage:

    orchestrate.py "ui click confirm" "error buzz" "coin pickup" \\
        --out packs/ui_kit --title "Mobile UI Kit" --preset mobile_ui \\
        --qa --preview --profiles unity,web

    orchestrate.py --seds designs/multi_timer_seds.json \\
        --out packs/timers --qa --preview

    orchestrate.py --preset ambience --out packs/amb --qa --fix \\
        --profiles fmod --lufs -18

Output tree:

    <out>/
      raw/                  batch_resolve output (wav/ogg per need)
      manifest.csv          which need -> which file, source, license
      batch_report.json     per-requirement ok/error
      qa_report.json        (--qa) full audit result
      qa_fixed/             (--qa --fix) normalized copies, originals untouched
      preview.html          (--preview) clickable audition page
      waves.json            (--preview) waveform/spectrum data for other tools
      <profile>/...         (--profiles) engine-ready export + export_manifest.csv
"""

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import batch_resolve as BR  # noqa: E402
import pack_qa as QA        # noqa: E402


def _run_py(args, cwd=None):
    """Run one of this skill's scripts as a subprocess; return parsed JSON."""
    cmd = [sys.executable, os.path.join(HERE, args[0])] + args[1:]
    p = subprocess.run(cmd, capture_output=True, cwd=cwd)
    out = p.stdout.decode("utf-8", "replace").strip()
    err = (p.stderr or b"").decode("utf-8", "replace").strip()
    try:
        data = json.loads(out[-65536:] if len(out) > 65536 else out)
    except Exception:
        data = {"raw": out[-2000:], "error": err[-2000:]}
    data["_rc"] = p.returncode
    return data


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def orchestrate(args):
    t0 = time.time()
    steps = []
    out_root = os.path.abspath(args.out)
    os.makedirs(out_root, exist_ok=True)

    def log(name, ok, detail=""):
        steps.append({"step": name, "ok": ok, "detail": detail})

    # ---- stage 1: gather needs ---------------------------------------------
    items = []
    if args.seds:
        doc = json.load(open(args.seds, encoding="utf-8"))
        sfx = doc.get("sfx") if isinstance(doc, dict) else doc
        for e in sfx or []:
            items.append({"query": "SEDS:%s:%s" %
                          (e.get("id", "?"), e.get("intent", e.get("trigger", ""))),
                          "id": e.get("id")})

    seeds = list(args.seed or [])
    if args.preset:
        for name in args.preset:
            for q in BR.PRESETS.get(name, []):
                seeds.append(q)
    items.extend({"query": q} for q in seeds)
    if not items:
        raise ValueError("nothing to do: pass --seed, --preset, or --seds")

    # ---- stage 2: batch resolve ---------------------------------------------
    raw_dir = os.path.join(out_root, "raw")
    report = BR.batch(items, raw_dir,
                      library=args.library, commercial=args.commercial,
                      duration=args.duration, provider=args.provider,
                      use_bank=not args.no_bank, realistic=args.realistic,
                      write_back=not args.no_write_back,
                      tag_delivery=args.tag, ffmpeg=args.ffmpeg)
    ok1 = report["failed"] == 0 or args.allow_failed
    log("resolve", ok1, "%d ok / %d failed" % (report["ok"], report["failed"]))
    if report["failed"] and not args.allow_failed:
        for f in report["failures"]:
            print(json.dumps(f, ensure_ascii=False, indent=1), file=sys.stderr)
        raise SystemExit(1)

    result = {
        "out": out_root,
        "created": _now(),
        "needs": len(items),
        "resolved": report["ok"],
        "failed": report["failed"],
        "manifest": report["manifest"],
        "steps": steps,
        "profiles": [],
        "preview": None,
    }

    # ---- stage 3: pack QA (optional) -----------------------------------------
    if args.qa:
        qa_dir = os.path.join(out_root, "qa_fixed") if args.fix else None
        qa_report = QA.audit(
            [os.path.join(raw_dir, n) for n in os.listdir(raw_dir)
             if n.lower().endswith((".wav", ".ogg", ".mp3", ".flac"))],
            args.ffmpeg, args.target_lufs, args.tol)
        if args.fix:
            qa_report = QA.fix_pack(
                [os.path.join(raw_dir, n) for n in os.listdir(raw_dir)
                 if n.lower().endswith((".wav", ".ogg", ".mp3", ".flac"))],
                qa_dir, args.target_lufs, args.ffmpeg, args.tp, args.tol)
        with open(os.path.join(out_root, "qa_report.json"), "w", encoding="utf-8") as f:
            json.dump(qa_report, f, ensure_ascii=False, indent=2, default=str)
        ok_qa = qa_report.get("ok", False) or qa_report.get("issue_count", 1) == 0
        if args.fix:
            # remaining.ok already applies the blocking set, so non-blocking
            # LOUDNESS_CAP warnings (crest-limited content, TP compliant)
            # don't trip the strict gate.
            ok_qa = qa_report.get("remaining", {}).get("ok", False)
        log("pack_qa", ok_qa,
            "issues=%d strict=%s" % (qa_report.get("issue_count", "?"), args.strict))
        result["qa"] = qa_report
        result["qa_strict_fail"] = (not ok_qa) if args.strict else False
        if args.strict and not ok_qa:
            # persist the report before failing so CI/agents can inspect it
            with open(os.path.join(out_root, "orchestrate_report.json"), "w",
                      encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print("QA_STRICT_FAIL issue_count=%s" %
                  qa_report.get("issue_count", "?"), file=sys.stderr)
            raise SystemExit(2)

    # ---- stage 4: preview page (optional) -------------------------------------
    if args.preview:
        src_dir = qa_dir if (args.qa and args.fix) else raw_dir
        hp = _run_py([os.path.join(HERE, "html_preview.py")]
                     # --out must be absolute; subprocess cwd is this repo
                     + ["--dir", src_dir,
                        "--out", os.path.join(out_root, "preview.html"),
                        "--title", args.title or os.path.basename(out_root),
                        "--data-waveform", os.path.join(out_root, "waves.json"),
                        "--ffmpeg", args.ffmpeg])
        result["preview"] = os.path.join(out_root, "preview.html")
        result["waves"] = os.path.join(out_root, "waves.json")
        log("preview", hp.get("_rc") == 0, "clips=%s" % hp.get("clips", "?"))

    # ---- stage 5: engine export (optional) -------------------------------------
    if args.profiles:
        src_dir = qa_dir if (args.qa and args.fix) else raw_dir
        ep = _run_py([os.path.join(HERE, "export_profiles.py"),
                      "--dir", src_dir,
                      "--out", os.path.join(out_root, "export"),
                      "--profile", args.profiles,
                      "--ffmpeg", args.ffmpeg]
                     + (["--lufs", str(args.lufs)] if args.lufs else []))
        ok_ep = ep.get("_rc") == 0 and ep.get("ok")
        log("export", ok_ep, "profiles=%s exported=%s" %
            (args.profiles, ep.get("exported", "?")))
        result["profiles"] = ep.get("manifest") if ok_ep else None
        if not ok_ep:
            print(json.dumps(ep, ensure_ascii=False, indent=1), file=sys.stderr)

    result["elapsed_sec"] = round(time.time() - t0, 1)
    with open(os.path.join(out_root, "orchestrate_report.json"), "w",
              encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="One-command sound-pack delivery: resolve -> QA -> preview -> export.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("seed", nargs="*", help="sound needs as free text")
    ap.add_argument("--preset", action="append", default=[],
                    choices=list(BR.PRESETS), help="built-in cue set (repeatable)")
    ap.add_argument("--seds", default=None, help="SEDS design JSON to deliver")
    ap.add_argument("--out", required=True, help="output pack directory")
    ap.add_argument("--title", default=None, help="preview page title")
    ap.add_argument("--library", default=BR.R.DEFAULT_LIBRARY)
    ap.add_argument("--commercial", action="store_true")
    ap.add_argument("--duration", type=float, default=5.0)
    ap.add_argument("--provider", default="auto")
    ap.add_argument("--no-bank", action="store_true")
    ap.add_argument("--realistic", action="store_true")
    ap.add_argument("--no-write-back", action="store_true")
    ap.add_argument("--tag", action="store_true")
    ap.add_argument("--allow-failed", action="store_true",
                    help="continue even if some needs fail to resolve")
    ap.add_argument("--qa", action="store_true", help="audit the pack")
    ap.add_argument("--fix", action="store_true",
                    help="with --qa: write normalized copies to qa_fixed/")
    ap.add_argument("--strict", action="store_true",
                    help="with --qa: exit code 2 if issues remain")
    ap.add_argument("--target-lufs", type=float, default=-18.0)
    ap.add_argument("--tol", type=float, default=3.0)
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--preview", action="store_true",
                    help="build offline HTML audition page")
    ap.add_argument("--profiles", default=None,
                    help="comma-separated engine profiles (unity,unreal,fmod,wwise,web,mobile)")
    ap.add_argument("--lufs", type=float, default=None,
                    help="normalize export to this LUFS (with --profiles)")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)

    try:
        return orchestrate(args)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())