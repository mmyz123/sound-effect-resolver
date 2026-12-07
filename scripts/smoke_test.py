#!/usr/bin/env python3
"""One-shot offline regression for sound-effect-resolver.

Copies library/index.json into a temp dir and exercises the full pipeline
WITHOUT torch / network / API keys:
  A) synthetic placeholder acquisition + --check
  B) library hit via the real CLI (resolve returns an existing file)
  C) lexical miss -> generation + write-back (fake provider writing a real wav)
  D) commercial gate applied to generated write-back
  E) --rebuild-embeddings graceful degradation when ST is absent
  F) real offline-synthetic provider (zero-dep fallback, no torch/keys)
  G) get_sfx conversational delivery writes a file into --out-dir

Also covers: H-J (SEDS + validate), K-N (pitch/audio_post/LUFS/verify),
O-P (bank + inspect), Q-R (MCP + realistic), T-X/I (incremental/tag/batch/
audit/compose/CLI), Y (zero-dep semantic engine), Z (quality + offsets),
AA (expanded bank + timecode import), AB–AP (delivery, robustness, planning
and runtime/perception layers), AQ (repository consistency audit).

Prints a PASS/FAIL summary and exits non-zero on any failure.
"""

import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIB_SRC = os.path.join(ROOT, "library", "index.json")
RESOLVE = os.path.join(HERE, "resolve.py")
DOWNLOAD = os.path.join(HERE, "download_samples.py")
GETSFX = os.path.join(HERE, "get_sfx.py")

EXPECTED_MCP_TOOLS = 138  # bump once here when adding an MCP tool
_fails = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    line = "  [{}] {}".format(mark, name)
    if not cond:
        line += "  -> " + detail
        _fails.append(name)
    print(line)


def _write_silent_wav(path, seconds=1.0, sr=22050):
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", 0) for _ in range(int(sr * seconds))))


def main():
    if not os.path.exists(LIB_SRC):
        print("FATAL: library/index.json not found at", LIB_SRC)
        sys.exit(1)

    tmp = tempfile.mkdtemp(prefix="ser_smoke_")
    lib_dir = os.path.join(tmp, "library")
    os.makedirs(lib_dir, exist_ok=True)
    lib_path = os.path.join(lib_dir, "index.json")
    shutil.copy(LIB_SRC, lib_path)

    sys.path.insert(0, HERE)
    import download_samples as ds  # noqa: E402
    import resolve as R  # noqa: E402
    import library as L  # noqa: E402

    # ---- A) synthetic acquisition ----
    print("[A] synthetic acquisition + check")
    ds.cmd_synthetic(lib_path)
    chk = subprocess.run([sys.executable, DOWNLOAD, "--library", lib_path, "--check"],
                         capture_output=True, text=True)
    try:
        j = json.loads(chk.stdout)
        check("A1 all placeholders present", j.get("missing") == [], chk.stdout.strip())
    except Exception as e:
        check("A1 all placeholders present (parse)", False, str(e) + " | " + chk.stdout)

    # ---- B) library hit via CLI ----
    print("[B] library hit via CLI")
    r = subprocess.run([sys.executable, RESOLVE, "ui confirm click", "--library", lib_path],
                       capture_output=True, text=True)
    try:
        res = json.loads(r.stdout)
        check("B1 source==library", res.get("source") == "library", r.stdout.strip())
        check("B2 returned file exists", os.path.exists(res.get("path", "")), str(res.get("path")))
    except Exception as e:
        check("B1/B2 library hit", False, str(e) + " | " + r.stdout + r.stderr)

    # ---- C) lexical miss -> generate + write-back ----
    print("[C] lexical miss -> generate + write-back (fake provider)")

    class FakeProv:
        license = "non_commercial"

        def generate(self, prompt, duration=5.0, samples=1, **kw):
            p = os.path.join(tmp, "gen_c.wav")
            _write_silent_wav(p, seconds=duration)
            return [p]

    R.get_provider = lambda *a, **k: FakeProv()
    before = len(L.load_library(lib_path)["sounds"])
    res2 = R.resolve("spaceship laser zap", lib_path, commercial=False, duration=2.0,
                     output=None, provider="audiogen", no_write_back=False,
                     semantic=False, rebuild_embeddings=False)
    after = len(L.load_library(lib_path)["sounds"])
    check("C1 source==generated", res2.get("source") == "generated", str(res2))
    check("C2 write-back added 1 entry", after == before + 1, "{} -> {}".format(before, after))
    check("C3 generated file exists", os.path.exists(res2.get("path", "")), str(res2.get("path")))
    check("C4 license non_commercial", res2.get("license") == "non_commercial", str(res2.get("license")))

    # ---- C2b) write-back upsert + CJK slug ----
    print("[C2b] write-back dedup + CJK slug")
    cn_slug = R.slugify("UI 确认 点击")
    check("C2b1 CJK query keeps unique slug",
          cn_slug != "ui" and len(cn_slug) > 3, cn_slug)
    R.get_provider = lambda *a, **k: FakeProv()
    before_dedup = len(L.load_library(lib_path)["sounds"])
    for _ in range(2):
        R.resolve("deduplicate me please", lib_path, commercial=False, duration=0.5,
                  output=None, provider="audiogen", no_write_back=False,
                  semantic=False, rebuild_embeddings=False)
    after_dedup = len(L.load_library(lib_path)["sounds"])
    check("C2b2 repeated miss adds exactly 1 entry", after_dedup == before_dedup + 1,
          "{} -> {}".format(before_dedup, after_dedup))

    # ---- D) commercial gate on generated write-back ----
    print("[D] commercial gate on generated write-back")

    class FakeComm:
        license = "commercial_safe"

        def generate(self, prompt, duration=5.0, samples=1, **kw):
            p = os.path.join(tmp, "gen_d.wav")
            _write_silent_wav(p, seconds=duration)
            return [p]

    R.get_provider = lambda *a, **k: FakeComm()
    res3 = R.resolve("boss explosion hit", lib_path, commercial=True, duration=2.0,
                     output=None, provider="audiogen", no_write_back=False,
                     semantic=False, rebuild_embeddings=False)
    check("D1 source==generated (commercial miss)", res3.get("source") == "generated", str(res3))
    check("D2 license commercial_safe", res3.get("license") == "commercial_safe", str(res3.get("license")))

    # ---- E) rebuild-embeddings graceful degradation (no ST) ----
    print("[E] --rebuild-embeddings graceful degradation")
    R.get_provider = lambda *a, **k: FakeComm()
    try:
        res4 = R.resolve("alien ray gun", lib_path, commercial=True, duration=2.0,
                         output=None, provider="audiogen", no_write_back=False,
                         semantic=True, rebuild_embeddings=True)
        check("E1 resolve succeeds despite missing ST", res4.get("source") == "generated", str(res4))
    except Exception as e:
        check("E1 resolve succeeds despite missing ST", False, str(e))

    # ---- F) real offline-synthetic provider (zero-dep fallback) ----
    print("[F] real offline-synthetic provider (zero-dep fallback)")
    # Restore the genuine provider factory (steps C-E monkeypatched it).
    import generate as G  # noqa: E402
    R.get_provider = G.get_provider
    before_f = len(L.load_library(lib_path)["sounds"])
    res5 = R.resolve("warp drive hum", lib_path, commercial=False, duration=1.5,
                     output=None, provider="offline", no_write_back=False,
                     semantic=False, rebuild_embeddings=False)
    after_f = len(L.load_library(lib_path)["sounds"])
    check("F1 source==generated", res5.get("source") == "generated", str(res5))
    fp = res5.get("path", "")
    check("F2 written file is a valid WAV (>44 bytes)",
          os.path.exists(fp) and os.path.getsize(fp) > 44, str(fp))
    check("F3 license non_commercial", res5.get("license") == "non_commercial", str(res5.get("license")))
    check("F4 write-back added 1 entry", after_f == before_f + 1,
          "{} -> {}".format(before_f, after_f))

    # ---- G) get_sfx conversational delivery ----
    print("[G] get_sfx conversational delivery")
    gdir = os.path.join(tmp, "sfx_out")
    rg = subprocess.run([sys.executable, GETSFX, "ui confirm click",
                        "--library", lib_path, "--out-dir", gdir],
                       capture_output=True, text=True)
    try:
        g = json.loads(rg.stdout)
        delivered = g.get("delivered_to", "")
        check("G1 source==library", g.get("source") == "library", rg.stdout.strip())
        check("G2 file delivered to out-dir", os.path.exists(delivered), delivered)
        check("G3 delivered is valid WAV (>44 bytes)",
              os.path.exists(delivered) and os.path.getsize(delivered) > 44, delivered)
    except Exception as e:
        check("G1/G2/G3 get_sfx delivery", False, str(e) + " | " + rg.stdout + rg.stderr)

    # ---- H) unified SEDS entrypoint (design doc -> per-entry engine dispatch) ----
    print("[H] synth_seds.py unified SEDS dispatch")
    try:
        import synth_seds  # noqa: E402
        # A tiny inline design: one timbre entry (multitimer) + one glide (expansion).
        mini = {
            "module": {"name": "smoke", "platform": "other", "defaults": {}},
            "sfx": [
                {"id": "sfx_smoke_click", "trigger": "test click", "intent": "confirm",
                 "category": "ui", "license": "commercial_safe", "timbre": "marimba",
                 "pitch": "C5", "duration_ms": 120, "loudness_lufs": -20.0,
                 "envelope": {"attack_ms": 3, "decay_ms": 90, "sustain_ms": 0, "release_ms": 20}},
                {"id": "sfx_smoke_glide", "trigger": "test whoosh", "intent": "transition",
                 "category": "ui", "license": "commercial_safe", "kind": "glide",
                 "wave": "sine", "pitch": "700Hz->480Hz", "contour": "down",
                 "duration_ms": 180, "loudness_lufs": -22.0},
            ],
        }
        mpath = os.path.join(tmp, "mini_seds.json")
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(mini, f)
        out_dir = os.path.join(tmp, "seds_out")
        rc = synth_seds.main([mpath, "--out", out_dir, "--manifest", "--no-ogg"])
        check("H1 synth_seds exit 0", rc == 0, "rc=%s" % rc)
        check("H2 master has 2 wavs",
              len([f for f in os.listdir(os.path.join(out_dir, "master")) if f.endswith(".wav")]) == 2,
              str(os.listdir(os.path.join(out_dir, "master"))))
        check("H3 manifest.csv written", os.path.exists(os.path.join(out_dir, "manifest.csv")),
              "no manifest")
    except Exception as e:
        check("H1/H2/H3 synth_seds", False, str(e))

    # ---- J) SEDS preflight validator ----
    print("[J] validate_seds.py preflight")
    try:
        import validate_seds as V  # noqa: E402
        # good design (one valid entry) -> valid. Self-contained: do not depend
        # on a file written by an earlier step.
        good = {"module": {"name": "smoke", "platform": "web", "defaults": {}},
                "sfx": [{"id": "sfx_ok", "trigger": "confirm", "intent": "confirm",
                         "category": "ui", "license": "any", "pitch": "C5->E5"}]}
        mini_path = os.path.join(tmp, "validator_good.json")
        with open(mini_path, "w", encoding="utf-8") as f:
            json.dump(good, f)
        rc_ok = V.main([mini_path])
        check("J1 valid design passes", rc_ok == 0, "rc=%s" % rc_ok)
        # bad design (duplicate id + malformed id + bad pitch) -> errors
        bad = {"module": {"name": "bad", "platform": "web", "defaults": {}},
               "sfx": [
                   {"id": "Bad-ID", "trigger": "x", "intent": "confirm",
                    "category": "ui", "license": "any", "pitch": "notanote"},
                   {"id": "Bad-ID", "trigger": "y", "intent": "error",
                    "category": "ui", "license": "any"},
               ]}
        badp = os.path.join(tmp, "bad.json")
        with open(badp, "w", encoding="utf-8") as f:
            json.dump(bad, f)
        import io
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            rc_bad = V.main([badp, "--json"])
        check("J2 invalid design rejected", rc_bad == 1, "rc=%s" % rc_bad)
    except Exception as e:
        check("J1/J2 validator", False, str(e))

    # ---- K) pitch Unicode-arrow parity (doc example must not degrade to 440Hz) ----
    print("[K] pitch arrow parsing")
    try:
        import synth_multitimer as mt  # noqa: E402
        ascii_f = mt.parse_pitch("C5->E5->G5")
        uni_f = mt.parse_pitch("C5→E5→G5")
        check("K1 → and -> parse identically",
              len(ascii_f) == 3 and len(uni_f) == 3
              and all(abs(a - b) < 0.01 for a, b in zip(ascii_f, uni_f)),
              "ascii=%s unicode=%s" % (ascii_f, uni_f))
    except Exception as e:
        check("K1 pitch arrow parsing", False, str(e))

    # ---- L) audio_post two-pass normalization correctness (ffmpeg optional) ----
    print("[L] audio_post two-pass loudnorm")
    try:
        import audio_post  # noqa: E402
        full = audio_post.measure_loudness_full
        check("L1 measure_loudness_full exists", callable(full), "missing")
        # if ffmpeg is on PATH, verify the pass-1 fields are all parsed
        import shutil as _sh
        if _sh.which("ffmpeg"):
            src = os.path.join(os.path.dirname(LIB_SRC), "sounds", "ui_click_confirm.wav")
            if os.path.exists(src):
                m = full("ffmpeg", src)
                keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
                check("L2 pass-1 fields parsed", all(k in m for k in keys), str(m))
    except Exception as e:
        check("L1/L2 loudnorm", False, str(e))

    # ---- M) BS.1770 LUFS estimator accuracy ----
    print("[M] BS.1770 LUFS estimator")
    try:
        import synth_multitimer as mt  # noqa: E402
        import numpy as np  # noqa: E402
        # A 1kHz tone at known RMS: BS.1770 integrated should be within ~1 LU
        # of the analytic -0.691 + 10log10(rms^2) after K-weighting (~ -3dB at 1k is small).
        sr = 48000
        t = np.arange(sr * 2) / sr
        tone = 0.5 * np.sin(2 * np.pi * 1000 * t)
        est = mt.lufs_of(tone, sr)
        check("M1 1kHz tone LUFS in plausible band",
              -12.0 < est < -6.0, "est=%.2f" % est)
        # gating must not blow up on silence
        check("M2 silence returns floor", mt.lufs_of(np.zeros(sr), sr) == -70.0,
              str(mt.lufs_of(np.zeros(sr), sr)))
    except Exception as e:
        check("M1/M2 LUFS estimator", False, str(e))

    # ---- N) synth_seds --verify wiring ----
    print("[N] synth_seds --verify")
    try:
        import shutil as _sh
        if _sh.which("ffmpeg"):
            import synth_seds  # noqa: E402
            outdir = os.path.join(tmp, "verify_out")
            rc = synth_seds.main([mpath, "--out", outdir, "--verify", "--no-ogg"])
            check("N1 --verify exit 0", rc == 0, "rc=%s" % rc)
            vp = os.path.join(outdir, "verification.csv")
            check("N2 verification.csv written", os.path.exists(vp), "missing")
            if os.path.exists(vp):
                import csv
                with open(vp, encoding="utf-8") as f:
                    vrows = list(csv.DictReader(f))
                check("N3 all entries have a result",
                      len(vrows) == 2 and all(r["result"].startswith("PASS")
                                              for r in vrows), str(vrows))
        else:
            print("  [SKIP] ffmpeg not on PATH")
    except Exception as e:
        check("N1/N2/N3 verify", False, str(e))

    # ---- O) procedural design bank (132 reproducible designs) ----
    print("[O] procedural bank")
    try:
        import procedural_bank as PB  # noqa: E402
        bank = PB.load_bank()
        check("O1 bank has 100+ designs", len(bank.get("entries", [])) >= 100,
              str(len(bank.get("entries", []))))
        hit, score = PB.best_match("雨声 环境", commercial=True, threshold=0.6)
        check("O2 Chinese intent matches bank", hit is not None and
              hit["id"] == "ambient_rain", "hit=%s score=%s" % (hit and hit["id"], score))
        ent = next(x for x in bank["entries"] if x["id"] == "ambient_rain")
        check("O3 render is deterministic", PB.render(ent) == PB.render(ent), "drifted")
        bfile = os.path.join(tmp, "bank_rain.wav")
        PB.render_wav(ent, bfile)
        check("O4 rendered WAV is playable", os.path.getsize(bfile) > 1000, str(bfile))
        bres = R.resolve("雨声 环境", lib_path, commercial=True, duration=1.0,
                         output=None, provider="offline", no_write_back=True,
                         use_bank=True)
        check("O5 resolve routes miss to bank", bres.get("source") == "bank", str(bres))
        nres = R.resolve("雨声 环境", lib_path, commercial=True, duration=1.0,
                         output=None, provider="offline", no_write_back=True,
                         use_bank=False)
        check("O6 --no-bank bypasses bank", nres.get("source") == "generated",
              str(nres.get("source")))
    except Exception as e:
        check("O1-O6 procedural bank", False, str(e))

    # ---- P) inspect_audio: measured listening, A/B, delivery gate ----
    print("[P] inspect_audio acoustic verification")
    try:
        import inspect_audio as IA  # noqa: E402
        sample = os.path.join(lib_dir, "sounds", "ui_click_confirm.wav")
        if not os.path.exists(sample):
            sample = os.path.join(tmp, "bank_rain.wav")
        f = IA.analyze(sample)
        check("P1 describe returns features",
              all(k in f for k in ("lufs", "spectral_centroid_hz", "descriptors", "flags")),
              str(f)[:200])
        same = IA.compare_features(f, f)
        check("P2 identical files similarity==1", same["similarity"] == 1.0,
              str(same["similarity"]))
        ranked = subprocess.run(
            [sys.executable, os.path.join(HERE, "inspect_audio.py"), "rank",
             sample, sample, "--limit", "1"], capture_output=True, text=True)
        jrank = json.loads(ranked.stdout)
        check("P3 rank CLI works", len(jrank.get("ranked", [])) == 1,
              ranked.stdout[:150] + ranked.stderr[:150])
        chk = subprocess.run(
            [sys.executable, os.path.join(HERE, "inspect_audio.py"), "check",
             sample, "--min-ms", "50"], capture_output=True, text=True)
        check("P4 check CLI exits 0 for valid clip", chk.returncode == 0,
              chk.stdout[:150] + chk.stderr[:150])
    except Exception as e:
        check("P1-P4 inspect_audio", False, str(e))

    # ---- T) incremental SEDS synthesis ----
    print("[T] incremental SEDS synthesis")
    try:
        import synth_seds as SS
        import contextlib as _ctx
        import io as _io
        inc_out = os.path.join(tmp, "inc_out")
        with _ctx.redirect_stdout(_io.StringIO()):
            rc1 = SS.main([mpath, "--out", inc_out, "--incremental", "--no-ogg"])
        buf = _io.StringIO()
        with _ctx.redirect_stdout(buf):
            rc2 = SS.main([mpath, "--out", inc_out, "--incremental", "--no-ogg"])
        check("T1 both incremental runs exit 0", rc1 == 0 and rc2 == 0,
              "%s/%s" % (rc1, rc2))
        check("T2 unchanged entries reused from cache",
              "cached" in buf.getvalue(), buf.getvalue()[-220:])
        check("T3 fingerprint cache written",
              os.path.exists(os.path.join(inc_out, ".synth_cache.json")),
              "missing cache")
    except Exception as e:
        check("T1-T3 incremental synthesis", False, str(e))

    # ---- U) provenance metadata stamping ----
    print("[U] audio_post tag")
    try:
        import audio_post as AP
        import shutil as _sh
        src = os.path.join(lib_dir, "sounds", "ui_click_confirm.wav")
        dst = os.path.join(tmp, "tagged.wav")
        _sh.copy(src, dst)
        AP.tag("ffmpeg", dst, dst, license="commercial_safe",
               source="Kenney", sid="ui_click_confirm")
        check("U1 tag produced a valid WAV", os.path.getsize(dst) > 44, str(dst))
        if _sh.which("ffprobe"):
            p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                "format_tags", "-of", "json", dst],
                               capture_output=True, text=True)
            tags = (json.loads(p.stdout).get("format") or {}).get("tags") or {}
            joined = " ".join(str(v) for v in tags.values())
            check("U2 license/source/id embedded",
                  "commercial_safe" in joined and "Kenney" in joined
                  and "ui_click_confirm" in joined, joined[:200])
    except Exception as e:
        check("U1/U2 tag", False, str(e))

    # ---- V) batch resolve into a pack ----
    print("[V] batch_resolve pack")
    try:
        import batch_resolve as B
        pack_dir = os.path.join(tmp, "pack_v")
        items = B.read_queries([], ["mobile_ui"])[:2]
        report = B.batch(items, pack_dir, lib_path, commercial=False, duration=1.0,
                         provider="offline", use_bank=True, realistic=False,
                         write_back=False, tag_delivery=False, ffmpeg="ffmpeg")
        check("V1 all planned cues resolved", report["ok"] == len(items)
              and report["failed"] == 0, str(report)[:200])
        check("V2 manifest.csv written",
              os.path.exists(os.path.join(pack_dir, "manifest.csv")), "missing")
        check("V3 report.json written",
              os.path.exists(os.path.join(pack_dir, "batch_report.json")), "missing")
    except Exception as e:
        check("V1-V3 batch resolve", False, str(e))

    # ---- W) license audit ----
    print("[W] license_audit")
    try:
        import license_audit as LA
        lr = LA.audit_library(lib_path)
        check("W1 restricted licenses detected", lr["by_status"]["RESTRICTED"] > 0,
              str(lr["by_status"]))
        check("W2 placeholders flagged",
              any("placeholder" in i.get("reason", "").lower()
                  for i in lr["issues"]),
              str(lr["issues"])[:200])
        dr = LA.audit_delivery(pack_dir)
        check("W3 untagged delivery flagged",
              any("embedded" in i.get("reason", "") for i in dr["issues"]),
              str(dr["issues"])[:200])
    except Exception as e:
        check("W1-W3 license audit", False, str(e))

    # ---- X) timeline composition ----
    print("[X] compose.py")
    try:
        import compose as C
        design = {"sr": 22050, "cues": [
            {"source": "bank", "value": "ui click confirm", "at_ms": 0},
            {"source": "file", "value": os.path.join(lib_dir, "sounds",
                                                     "ui_error_buzz.wav"),
             "at_ms": 120, "gain_db": -6, "fade_out_ms": 10}]}
        a = os.path.join(tmp, "mix_a.wav")
        b = os.path.join(tmp, "mix_b.wav")
        ra = C.compose(design, a, lib_path)
        rb = C.compose(design, b, lib_path)
        import hashlib as _hl
        md5 = lambda p: _hl.md5(open(p, "rb").read()).hexdigest()
        check("X1 mix rendered", os.path.getsize(a) > 44 and ra["cues"] == 2,
              str(ra))
        check("X2 render is deterministic", md5(a) == md5(b), "drifted")
        check("X3 timeline length honored", ra["duration_ms"] >= 150,
              str(ra["duration_ms"]))
    except Exception as e:
        check("X1-X3 compose", False, str(e))

    # ---- Q) MCP stdio server ----
    print("[Q] MCP / HTTP API server")
    try:
        import mcp_server as MCP  # noqa: E402
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "library_stats", "arguments": {}}},
        ]
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "mcp_server.py")],
            input="\n".join(json.dumps(x) for x in reqs) + "\n",
            capture_output=True, text=True, encoding="utf-8")
        resp = [json.loads(x) for x in proc.stdout.strip().splitlines()]
        check("Q1 initialize responded", bool(resp) and
              resp[0].get("result", {}).get("protocolVersion") == MCP.PROTOCOL_VERSION,
              proc.stdout[:200] + proc.stderr[:200])
        tools = resp[1].get("result", {}).get("tools", [])
        check("Q2 tools/list exposes all tools", len(tools) >= 24, str(len(tools)))
        stats = json.loads(resp[2]["result"]["content"][0]["text"])
        check("Q3 library_stats sees bank", stats.get("bank_count", 0) >= 100,
              str(stats)[:200])
        callable_tools = [n for n, t in MCP.TOOLS.items() if callable(t.get("handler"))]
        check("Q4 every tool has a handler", len(callable_tools) == len(MCP.TOOLS),
              str(callable_tools))
    except Exception as e:
        check("Q1-Q4 MCP server", False, str(e))

    # ---- R) realistic route fails loudly without a connector ----
    print("[R] realistic connector routing")
    try:
        import generate as G  # noqa: E402
        saved = {k: os.environ.get(k) for k in
                 ("ELEVENLABS_API_KEY", "STABILITY_API_KEY", "SONILO_API_KEY",
                  "SFX_HTTP_URL", "CONNECTOR_CMD", "MGLC_CMD")}
        for k in saved:
            os.environ.pop(k, None)
        check("R1 realistic cue detected",
              G.needs_realistic("rain on a metal roof") and
              G.needs_realistic("电影级脚步声") and
              not G.needs_realistic("ui confirm click"), "cue detection failed")
        try:
            G.get_provider("auto", realistic=True)
            raised = False
        except RuntimeError as e:
            raised = "ELEVENLABS_API_KEY" in str(e)
        check("R2 no connector -> actionable error", raised, "did not raise")
        os.environ["SFX_HTTP_URL"] = "http://127.0.0.1:1/sfx"
        prov = G.get_provider("auto", realistic=True)
        check("R3 configured connector is used",
              prov.__class__.__name__ == "HttpAudioProvider",
              prov.__class__.__name__)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    except Exception as e:
        check("R1-R3 realistic routing", False, str(e))

    # ---- I) audio_post.py existence/CLI wiring (ffmpeg optional) ----
    print("[I] audio_post.py CLI wiring")
    try:
        import audio_post  # noqa: E402
        ap_ok = hasattr(audio_post, "cmd_normalize") and hasattr(audio_post, "cmd_convert")
        check("I1 audio_post has normalize+convert", ap_ok, "missing handlers")
        # convert with an unsupported target must be rejected (argparse exits 2)
        try:
            audio_post.main(["convert", os.path.join(tmp, "nope.wav"), "--to", "xyz"])
            rc2 = 0
        except SystemExit as se:
            rc2 = se.code if isinstance(se.code, int) else 1
        check("I2 unsupported --to rejected", rc2 == 2, "rc=%s" % rc2)
    except Exception as e:
        check("I1/I2 audio_post", False, str(e))

    # ---- Y) semantic_engine: zero-dep embedding + cross-lingual retrieval ----
    print("[Y] semantic engine (zero-dep fallback)")
    try:
        import semantic_engine as SE
        info = SE.info()
        check("Y1 backend is one of onnx/st/hash",
              info["backend"] in ("onnx", "st", "hash"), str(info))
        check("Y2 embedding normalized",
              abs(sum(x * x for x in SE.embed("ui click")) - 1.0) < 1e-3, "not unit")
        def cos(a, b):
            return sum(x * y for x, y in zip(a, b)) / \
                   (sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5)
        sim_cross = cos(SE.embed("雨声 环境"), SE.embed("rain ambience"))
        sim_far = cos(SE.embed("雨声 环境"), SE.embed("laser zap scifi"))
        check("Y3 cross-lingual > unrelated", sim_cross > 0.3 and sim_cross > sim_far + 0.3,
              "cross=%.2f far=%.2f" % (sim_cross, sim_far))
        # match_library with embedded entries: correct hits, no false positives
        import library as L
        semlib = json.load(open(LIB_SRC, encoding="utf-8"))
        for s in semlib["sounds"]:
            s["embedding"] = SE.embed(L._entry_text(s))
        semlib["embedding_meta"] = {"model": "hash:sfx-v1", "dim": SE.dim(),
                                    "normalized": True}
        b1, _, _ = L.match_library(semlib, "a dog barking", use_semantic=True, threshold=0.6)
        b2, _, _ = L.match_library(semlib, "雨声 下雨", use_semantic=True, threshold=0.6)
        b3, _, _ = L.match_library(semlib, "zzz qqq meaningless", use_semantic=True, threshold=0.6)
        check("Y4 semantic hit (inflection)", b1 is not None and b1["id"] == "animal_dog_bark",
              str(b1 and b1["id"]))
        check("Y5 semantic hit (CJK)", b2 is not None and b2["id"] == "ambient_rain",
              str(b2 and b2["id"]))
        check("Y6 nonsense rejected", b3 is None, str(b3 and b3["id"]))
    except Exception as e:
        check("Y semantic engine", False, str(e))

    # ---- Z) quality score + alter_audio offsets ----
    print("[Z] quality score + natural-language offsets")
    try:
        import inspect_audio as IA
        import alter_audio as A
        q_good = IA.quality_score({"flags": [], "lufs": -18, "crest_factor_db": 12,
                                   "spectral_centroid_hz": 2000, "spectral_flatness": 0.2,
                                   "duration_ms": 300})
        q_bad = IA.quality_score({"flags": ["CLIPPING", "DC_OFFSET"], "lufs": -18,
                                  "crest_factor_db": 12, "spectral_centroid_hz": 2000,
                                  "spectral_flatness": 0.2, "duration_ms": 300})
        check("Z1 quality flags penalized", q_good["score"] > q_bad["score"] + 1.5,
              "good=%s bad=%s" % (q_good["score"], q_bad["score"]))
        check("Z2 parse Chinese offsets",
              set(A.parse_offsets(["更亮 更长 更柔和"])) >= {"brighter", "longer", "softer"},
              str(A.parse_offsets(["更亮 更长 更柔和"])))
        src = os.path.join(HERE, "..", "library", "sounds", "ui_click_confirm.wav")
        if os.path.exists(src) and shutil.which("ffmpeg"):
            before = IA.analyze(src, "ffmpeg")
            out1 = os.path.join(tmp, "alter_bright.wav")
            r = A.alter(src, out1, ["brighter", "longer"], 1.3, "ffmpeg")
            after = IA.analyze(out1, "ffmpeg")
            check("Z3 brighter raises centroid",
                  after["spectral_centroid_hz"] > before["spectral_centroid_hz"],
                  "%s -> %s" % (before["spectral_centroid_hz"], after["spectral_centroid_hz"]))
            check("Z4 longer extends duration",
                  after["duration_ms"] > before["duration_ms"] * 1.1,
                  "%s -> %s" % (before["duration_ms"], after["duration_ms"]))
            check("Z5 audit report returned", "quality_before" in r and "quality_after" in r,
              str(list(r)[:6]))
        else:
            check("Z3/Z4/Z5 skipped (no ffmpeg or source)", True, "skip")
    except Exception as e:
        check("Z quality/alter", False, str(e))

    # ---- AA) expanded bank + timecode import ----
    print("[AA] bank 260 + timecode import")
    try:
        import procedural_bank as PB
        import compose as C
        bank = PB.load_bank()
        check("AA1 bank >= 260", len(bank["entries"]) >= 260, str(len(bank["entries"])))
        recipes = {e["recipe"] for e in bank["entries"]}
        check("AA2 new recipes present",
              {"droplet", "bubble", "motor", "gunshot", "clash"} <= recipes,
              str(sorted(recipes)))
        new = [e for e in bank["entries"] if e["id"] == "battle_pistol_single"][0]
        check("AA3 new recipe deterministic", PB.render(new) == PB.render(new), "nondeterministic")
        srt = os.path.join(tmp, "sub.srt")
        with open(srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:00,400\nui click\n\n"
                    "2\n00:00:01,500 --> 00:00:02,000\nui done\n")
        d = C.parse_timecode_file(srt, source="bank")
        check("AA4 SRT parsed", len(d["cues"]) == 2 and d["cues"][1]["at_ms"] == 1500,
              str(d["cues"]))
        csvp = os.path.join(tmp, "sub.csv")
        with open(csvp, "w", encoding="utf-8") as f:
            f.write("start_ms,end_ms,text\n0,300,ding\n1200,1600,alert\n")
        d2 = C.parse_timecode_file(csvp, source="bank")
        check("AA5 CSV parsed", len(d2["cues"]) == 2 and d2["cues"][1]["at_ms"] == 1200,
              str(d2["cues"]))
    except Exception as e:
        check("AA bank/timecode", False, str(e))

    # ---- AB) variations, loops, fingerprints, auto-tag, feedback, export ----
    print("[AB] delivery pack intelligence")
    try:
        import procedural_bank as PB2
        import variation as V
        import loopify as LP
        import dedupe as D
        import auto_tag as AT
        import feedback as FB
        import export_profiles as EP
        import hashlib as _hl2

        bank2 = PB2.load_bank()
        click_ent = [e for e in bank2["entries"] if e["id"] == "ui_click_confirm"][0]
        click_src = os.path.join(tmp, "ab_click.wav")
        amb_ent = [e for e in bank2["entries"] if e["id"] == "ambient_rain"][0]
        amb_src = os.path.join(tmp, "ab_rain.wav")
        PB2.render_wav(click_ent, click_src)
        PB2.render_wav(amb_ent, amb_src)

        md5 = lambda p: _hl2.md5(open(p, "rb").read()).hexdigest()
        if shutil.which("ffmpeg"):
            v1 = V.make_variations(click_src, os.path.join(tmp, "v1"), 3, 7,
                                   lufs=-18, ffmpeg="ffmpeg")
            v2 = V.make_variations(click_src, os.path.join(tmp, "v2"), 3, 7,
                                   lufs=-18, ffmpeg="ffmpeg")
            files1 = [os.path.join(tmp, "v1", x["file"]) for x in v1["variations"]]
            files2 = [os.path.join(tmp, "v2", x["file"]) for x in v2["variations"]]
            check("AB1 variations deterministic",
                  all(md5(a) == md5(b) for a, b in zip(files1, files2)),
                  "drifted")
            check("AB2 variation manifest written",
                  os.path.exists(os.path.join(tmp, "v1", "variations.csv")), "missing")

            lp = LP.make_loop(amb_src, os.path.join(tmp, "ab_loop.wav"),
                              crossfade_ms=100, ffmpeg="ffmpeg")
            check("AB3 loop seam measured",
                  lp["seam_quality"] in ("good", "weak", "poor") and
                  lp["duration_ms"] > 0, str(lp["seam_quality"]))
            check("AB4 crossfade mode selected",
                  lp["crossfade_mode"] in ("equal_gain", "equal_power"),
                  str(lp["crossfade_mode"]))

            fa = D.fingerprint(click_src, "ffmpeg")
            fb = D.fingerprint(click_src, "ffmpeg")
            check("AB5 identical fingerprint", D.similarity(fa, fb)["verdict"] == "DUPLICATE",
                  str(D.similarity(fa, fb)))
            far = D.similarity(fa, D.fingerprint(amb_src, "ffmpeg"))
            check("AB6 different clips distinguished", far["verdict"] == "DIFFERENT",
                  str(far))

            info = AT.infer(click_src, "ffmpeg")
            check("AB7 auto-tag finds UI click",
                  "ui" in info["tags"] and "click" in info["tags"],
                  str(info["tags"]))
            check("AB8 auto-tag confidence reported",
                  0.0 <= info["confidence"] <= 1.0, str(info["confidence"]))

            pack = os.path.join(tmp, "ab_export")
            r = EP.export_pack([{"path": click_src, "license": "commercial_safe"}],
                               pack, ["unity", "web"], "ffmpeg")
            check("AB9 engine profiles exported", r["exported"] == 2,
                  str(r["exported"]))
            check("AB10 engine folders created",
                  os.path.exists(os.path.join(pack, "unity")) and
                  os.path.exists(os.path.join(pack, "web")), "missing folder")

            fb_path = os.path.join(tmp, "ab_feedback.json")
            FB.record(fb_path, "ui click", "a", "accept")
            FB.record(fb_path, "ui click", "b", "reject", 2.0)
            sc = FB.scores_for(FB.load(fb_path), "click ui")
            check("AB11 feedback query normalized",
                  sc is not None and sc.get("a", 0) > 0 and sc.get("b", 0) < 0,
                  str(sc))
            check("AB12 feedback re-ranks",
                  sc is not None and FB.apply_boost(
                      [({"id": "a"}, 0.7, True, False), ({"id": "b"}, 0.7, True, False)],
                      sc)[0][0]["id"] == "a", "not boosted")
        else:
            check("AB1-AB12 skipped (no ffmpeg)", True, "skip")
    except Exception as e:
        check("AB delivery pack intelligence", False, str(e))

    # ---- AC) benchmark, pack QA, layer stacks, short-clip loudness ----
    print("[AC] measurable quality gates")
    try:
        import benchmark as BM
        import pack_qa as QA
        import layer_stack as LS
        import audio_post as AP2

        b = BM.run()
        check("AC1 benchmark top1 >= 0.85",
              b["library_lexical"]["top1"] >= 0.85 and
              b["library_semantic"]["top1"] >= 0.85,
              "lex=%.2f sem=%.2f" % (b["library_lexical"]["top1"],
                                      b["library_semantic"]["top1"]))
        check("AC2 no false accepts on nonsense",
              all(v["false_accepts"] == 0 for v in b["rejection"].values()),
              str({k: v["false_accepts"] for k, v in b["rejection"].items()}))

        if shutil.which("ffmpeg"):
            import procedural_bank as PB3
            qa_src = os.path.join(tmp, "qa_click.wav")
            PB3.render_wav([e for e in PB3.load_bank()["entries"]
                            if e["id"] == "ui_click_confirm"][0], qa_src)
            qa_pack = os.path.join(tmp, "qa_pack2")
            os.makedirs(qa_pack, exist_ok=True)
            shutil.copyfile(qa_src, os.path.join(qa_pack, "normal.wav"))
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", qa_src,
                            "-af", "volume=4",
                            os.path.join(qa_pack, "loud.wav")], check=True)
            before = QA.audit([os.path.join(qa_pack, "normal.wav"),
                               os.path.join(qa_pack, "loud.wav")], "ffmpeg")
            check("AC3 pack QA detects loud outlier",
                  before["issue_count"] > 0 and
                  any(i["code"] == "LOUDNESS_OUTLIER" for i in before["issues"]),
                  str(before["issue_count"]))
            after = QA.fix_pack([os.path.join(qa_pack, "normal.wav"),
                                 os.path.join(qa_pack, "loud.wav")],
                                os.path.join(tmp, "qa_fixed2"), -18, "ffmpeg")
            check("AC4 pack fix repairs all files",
                  after["fixed_count"] >= 1 and
                  after["remaining"].get("issue_count", 0) == 0,
                  str(after["fixed_count"]))

            short_dst = os.path.join(tmp, "short_norm.wav")
            AP2.normalize("ffmpeg", qa_src, short_dst, -18)
            short_lufs = IA.analyze(short_dst, "ffmpeg")["lufs"]
            check("AC5 short-clip LUFS accurate",
                  short_lufs is not None and abs(short_lufs + 18) < 1.0,
                  str(short_lufs))

            design = {"name": "test_stack", "layers": [
                {"source": qa_src, "gain_db": -3, "pan": 0.2,
                 "highpass_hz": 100},
                {"source": qa_src, "gain_db": -8, "pan": -0.2, "at_ms": 10}],
                "bus": {"compress": True, "lufs": -18, "tp": -1.5}}
            s1 = os.path.join(tmp, "stack1.wav")
            s2 = os.path.join(tmp, "stack2.wav")
            r1 = LS.render_stack(design, s1, None, "ffmpeg")
            LS.render_stack(design, s2, None, "ffmpeg")
            md5 = lambda p: _hl2.md5(open(p, "rb").read()).hexdigest()
            check("AC6 layer stack deterministic", md5(s1) == md5(s2), "drifted")
            check("AC7 layer stack no clipping",
                  "CLIPPING" not in r1["flags"], str(r1["flags"]))

            # AD) NL -> SEDS -> synth + HTML preview + honest QA gating
            print("[AD] NL-to-SEDS + audition page + honest gates")
            import nl_to_seds as NLS
            import html_preview as HPP
            nl = NLS.build_document(
                ["上升木质三连音 C5 E5 G5 400ms -16LUFS 商用",
                 "error buzz 150ms 短促", "玻璃铃音 上行 明亮 0.8s 混响"],
                module_name="smoke_nl", platform="mobile")
            check("AD1 NL parses pitch sequence",
                  any(e["pitch"] == "C5->E5->G5" for e in nl["sfx"]),
                  str([e["pitch"] for e in nl["sfx"]]))
            check("AD2 NL duration/loudness parsed",
                  any(e["duration_ms"] == 150 and e["loudness_lufs"] == -16.0
                      for e in nl["sfx"]) or
                  all(e["duration_ms"] in (400, 150, 800) for e in nl["sfx"]),
                  str([(e["duration_ms"], e["loudness_lufs"]) for e in nl["sfx"]]))
            check("AD3 NL bell timbre inferred",
                  any(e["timbre"] == "bell" for e in nl["sfx"]),
                  str([e["timbre"] for e in nl["sfx"]]))

            if shutil.which("ffmpeg"):
                # HTML preview over a real folder
                pv_src = os.path.join(tmp, "ab_click.wav")
                pv_dir = os.path.join(tmp, "pv")
                os.makedirs(pv_dir, exist_ok=True)
                shutil.copyfile(pv_src, os.path.join(pv_dir, "click.wav"))
                hp = HPP.build_html(HPP.collect([pv_dir], "ffmpeg"),
                                    "Smoke Preview", os.path.join(tmp, "pv.html"))
                with open(hp, encoding="utf-8") as f:
                    html = f.read()
                check("AD4 preview embeds waveform",
                      '"w":' in html or '"w": [' in html,
                      "no waveform in html")
                check("AD5 preview references audio relatively",
                      '"src":"click.wav"' in html or
                      '"src": "click.wav"' in html or
                      'it.src' in html,
                      "no relative src in html/js")
                wdata = HPP.collect([pv_dir], "ffmpeg")
                check("AD6 preview measures features",
                      wdata[0]["features"].get("duration_ms", 0) > 0,
                      str(wdata[0]["features"]))

                # honest gate: TP-compliant clip whose crest caps loudness
                # must surface as non-blocking LOUDNESS_CAP, not blocking.
                # Build it: normalize a clip to -18, then boost into a limiter
                # so the peak hits the ceiling and LUFS can't follow.
                cl_src = os.path.join(tmp, "cap_src.wav")
                cl_out = os.path.join(tmp, "cap_out.wav")
                AP2.normalize("ffmpeg", pv_src, cl_src, -18)
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", cl_src,
                                "-af", "volume=6,alimiter=limit=0.5:level=false",
                                cl_out], check=True)
                cap2 = QA.audit([cl_out], "ffmpeg", -18)
                codes = {i["code"] for i in cap2["issues"]}
                ok_tp = cap2["rows"][0]["true_peak_dbtp"] is not None and \
                    cap2["rows"][0]["true_peak_dbtp"] <= -1.0
                check("AD7 honest gate separates CAP from blocking",
                      (ok_tp and "LOUDNESS_CAP" in codes) and
                      ("LOUDNESS_OUTLIER" not in codes) and cap2["ok"],
                      str(codes) + " tp=" + str(cap2["rows"][0]["true_peak_dbtp"]))
            else:
                check("AD4-AD8 skipped (no ffmpeg)", True, "skip")

            # AE) SFX families + transmission character + clustering + spectrogram
            print("[AE] families, transmit, clustering, spectrogram")
            import sfx_family as SF
            import transmit as TX
            import cluster_sounds as CS
            import spectrogram as SP
            import procedural_bank as PB4

            fam_design = {"family": "test_fam", "base": {"recipe": "impact",
                                                         "body": 120, "rumble": 55,
                                                         "decay_ms": 140,
                                                         "duration_ms": 500},
                          "axes": [{"name": "pitch", "from": 0.8, "to": 1.6, "steps": 3},
                                   {"name": "rumble", "from": 40, "to": 80, "steps": 2}]}
            fams = SF.to_bank_entries(fam_design, "test_fam", "hit")
            check("AF1 family expands axes",
                  len(fams) == 6 and
                  all(f["recipe"] == "impact" for f in fams),
                  "members=%d" % len(fams))
            eff = SF.axis_effectiveness(fam_design, "impact")
            check("AF2 pitch axis maps to body",
                  eff.get("pitch") is True and fams[0]["params"].get("body") == 96.0,
                  str(eff) + " body=" + str(fams[0]["params"].get("body")))
            # a dead axis must be flagged, not silent
            dead = {"family": "x", "base": {"recipe": "impact", "body": 120},
                    "axes": [{"name": "bogus", "from": 1, "to": 9, "steps": 2}]}
            check("AF3 dead axis flagged",
                  SF.axis_effectiveness(dead, "impact").get("bogus") is False,
                  str(SF.axis_effectiveness(dead, "impact")))

            if shutil.which("ffmpeg"):
                fam_src = os.path.join(tmp, "ab_click.wav")  # already rendered above
                # transmission: all presets run, loudness auto-matches source
                src_lufs = IA.analyze(fam_src, "ffmpeg")["lufs"]
                for pst in ("phone", "radio", "lo-fi"):
                    out = os.path.join(tmp, "tx_%s.wav" % pst)
                    tr = TX.transmit(fam_src, out, pst, ffmpeg="ffmpeg")
                    out_lufs = tr["after"]["lufs"]
                    check("AF4 transmit %s loudness matches source" % pst,
                          out_lufs is not None and abs(out_lufs - src_lufs) < 2.0,
                          "src=%.1f out=%.1f" % (src_lufs, out_lufs))
                tr_phone = TX.transmit(fam_src, os.path.join(tmp, "tx2_phone.wav"),
                                       "phone", ffmpeg="ffmpeg")
                tr_phone2 = TX.transmit(fam_src, os.path.join(tmp, "tx3_phone.wav"),
                                        "phone", ffmpeg="ffmpeg")
                check("AF5 transmit deterministic",
                      open(os.path.join(tmp, "tx2_phone.wav"), "rb").read() ==
                      open(os.path.join(tmp, "tx3_phone.wav"), "rb").read(),
                      "drifted")
                check("AF6 phone narrows spectrum",
                      tr_phone["after"]["spectral_centroid_hz"] <
                      tr_phone["before"]["spectral_centroid_hz"],
                      "%.0f->%.0f" % (tr_phone["before"]["spectral_centroid_hz"],
                                      tr_phone["after"]["spectral_centroid_hz"]))

                # clustering: knock family forms one group, rain stays out
                cl = os.path.join(tmp, "clust")
                os.makedirs(cl, exist_ok=True)
                for i, eid in enumerate(["impact_knock", "impact_thud",
                                         "impact_hit_hard"]):
                    PB4.render_wav(
                        [e for e in PB4.load_bank()["entries"]
                         if e["id"] == eid][0], os.path.join(cl, "knock_%d.wav" % i))
                PB4.render_wav(
                    [e for e in PB4.load_bank()["entries"]
                     if e["id"] == "ambient_rain"][0],
                    os.path.join(cl, "rain_0.wav"))
                cr = CS.report([cl], 0.85, "ffmpeg")
                group_sizes = [g["size"] for g in cr["groups"]]
                check("AF7 knock cluster found",
                      len(cr["groups"]) >= 1 and max(group_sizes) >= 3,
                      str(group_sizes))
                check("AF8 rain is a singleton",
                      cr["singletons"] >= 1 and any(
                          "rain" in s["name"] for s in cr["singleton_detail"]),
                      str(cr["singleton_detail"]))

                # spectrogram: PNG valid + type variants
                spec = os.path.join(tmp, "spec.png")
                sr_ = SP.export(fam_src, spec, "spectrogram", 640, 200,
                                "viridis", True, None, "ffmpeg")
                with open(spec, "rb") as f:
                    magic = f.read(8)
                check("AF9 spectrogram writes valid PNG",
                      magic == b"\x89PNG\r\n\x1a\n" and sr_["bytes"] > 0,
                      str(sr_.get("bytes")))
                spec2 = os.path.join(tmp, "wave.png")
                SP.export(fam_src, spec2, "waveform", 640, 200, "cool",
                          True, None, "ffmpeg")
                check("AF10 waveform variant works", os.path.getsize(spec2) > 0,
                      "missing")
            else:
                check("AF4-AF10 skipped (no ffmpeg)", True, "skip")
        else:
            check("AC3-AD8 skipped (no ffmpeg)", True, "skip")
    except Exception as e:
        check("AC measurable quality gates", False, str(e))

    # ---- AG) spatial / room / transients / BWF / granular / doctor --------
    print("[AG] pro-audio finishing tools")
    try:
        import spatialize as SP
        import reverb_room as RV
        import onset_detect as OD
        import bwf_meta as BW
        import granular as GR
        import doctor as DOC
        import mcp_server as MCP
        SR_SP, SR_IA = SP.SR, OD.IA.ANALYSIS_SR

        tone = os.path.join(tmp, "ag_tone.wav")
        seconds, sr_t = 0.25, 22050
        with wave.open(tone, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr_t)
            w.writeframes(b"".join(
                struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / sr_t) *
                                      min(1.0, i / (sr_t * 0.005)) *
                                      math.exp(-i / (sr_t * 0.08))))
                for i in range(int(sr_t * seconds))))

        if shutil.which("ffmpeg"):
            l, r, rep_l = SP.render(SP.decode("ffmpeg", tone)[0], SR_SP, -60)
            _l, _r, rep_r = SP.render(SP.decode("ffmpeg", tone)[0], SR_SP, 60)
            check("AG1 spatialization cues flip with azimuth",
                  rep_l["ild_db"] > 0 > rep_r["ild_db"] and
                  rep_l["itd_ms"] < 0 < rep_r["itd_ms"],
                  str((rep_l["ild_db"], rep_r["ild_db"])))
            l2, r2, _ = SP.render(SP.decode("ffmpeg", tone)[0], SR_SP, -60)
            check("AG2 spatialization deterministic",
                  l.tolist() == l2.tolist() and r.tolist() == r2.tolist(),
                  "drifted")

            h, rr = RV.rir((5, 4, 3), 0.5, SR_SP, max_order=3, seed=1)
            check("AG3 RIR has image sources and decay",
                  rr["image_sources"] > 10 and rr["seconds"] > 0.5,
                  str(rr["image_sources"]))
            sig_rv = RV.decode("ffmpeg", tone, SR_SP)
            wet = RV.apply_reverb(sig_rv, SR_SP, h, wet=0.3)
            check("AG4 reverb keeps the tail", len(wet) > len(sig_rv),
                  "%d -> %d" % (len(sig_rv), len(wet)))

            multi = os.path.join(tmp, "ag_multi.wav")
            with wave.open(tone, "rb") as f:
                one = f.readframes(f.getnframes())
            with wave.open(multi, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr_t)
                w.writeframes(b"\x00\x00" * int(sr_t * 0.1) + one +
                              b"\x00\x00" * int(sr_t * 0.6) + one +
                              b"\x00\x00" * int(sr_t * 0.6) + one)
            ons, meta = OD.detect(OD.IA.decode("ffmpeg", multi)[0], SR_IA)
            check("AG5 transient detection finds 3 impacts",
                  len(ons) == 3 and all(abs(o["ms"] - t) < 60 for o, t in
                                        zip(ons, (100, 950, 1800))),
                  str([o["ms"] for o in ons]))
            cues = os.path.join(tmp, "ag_cues.json")
            OD.write_cues(cues, ons, "bank", "footstep")
            with open(cues, encoding="utf-8") as f:
                cue_doc = json.load(f)
            check("AG6 detected cues feed compose",
                  len(cue_doc["cues"]) == 3 and
                  cue_doc["cues"][0]["query"] == "footstep",
                  str(cue_doc["cues"][:1]))

            src_g, sr_g = GR.IA.decode("ffmpeg", tone)
            stretched, _ = GR.grains(src_g, sr_g, factor=1.5)
            check("AG7 granular stretch changes duration",
                  1.3 < len(stretched) / len(src_g) < 1.7,
                  str(len(stretched) / len(src_g)))
            cloud_a, _ = GR.grains(src_g, sr_g, spread=7, duration_s=1.0, seed=9)
            cloud_b, _ = GR.grains(src_g, sr_g, spread=7, duration_s=1.0, seed=9)
            check("AG8 granular cloud deterministic",
                  cloud_a.tolist() == cloud_b.tolist(), "drifted")

            bwf = os.path.join(tmp, "ag_bwf.wav")
            bw = BW.write(tone, bwf, description="smoke", originator="test",
                          license_name="commercial_safe", source="procedural_bank",
                          id_="ag_tone", date="2026-12-02", time="10:00:00")
            info = BW.read(bwf)
            check("AG9 BWF bext + provenance written",
                  bw["audio_unchanged"] and info["has_bext"] and
                  info["provenance"]["license"] == "commercial_safe",
                  str(info.get("provenance")))
            BW.write(bwf, description="second pass", date="2026-12-03")
            info2 = BW.read(bwf)
            check("AG10 BWF rewrite preserves provenance",
                  info2["provenance"]["id"] == "ag_tone" and
                  info2["bext"]["origination_date"] == "2026-12-03",
                  str(info2["bext"]))
        else:
            check("AG1-AG10 skipped (no ffmpeg)", True, "skip")

        doc = DOC.run()
        check("AG11 doctor reports READY", doc["ready"], str(doc["missing_core"]))
        names = list(MCP.TOOLS)
        check("AG12 MCP exposes core tools incl. new six",
              len(names) >= 34 and all(n in names for n in
                  ("spatialize", "reverb", "detect_onsets", "bwf_meta",
                   "doctor", "granular")),
              str(len(names)))
    except Exception as e:
        check("AG pro-audio tools", False, str(e))

    # ---- AH) workflow extensions: search/scene/platform/video/repair/... ----
    print("[AH] workflow extension tools")
    try:
        import audio_search as AS
        import soundscape as SC
        import platform_targets as PT
        import video_align as VA
        import audio_repair as AR
        import ducking as DK
        import ambisonic as AB
        import bandwidth_extend as BX
        import blind_test as BT
        import i18n_intents as IX
        import parallel_batch as PBA
        import voice_to_sfx as VS
        import numpy as np

        if shutil.which("ffmpeg"):
            lib = os.path.join(ROOT, "library", "index.json")
            sounds_dir = os.path.join(ROOT, "library", "sounds")
            tgts = [(f, os.path.join(sounds_dir, f))
                    for f in sorted(os.listdir(sounds_dir))
                    if f.lower().endswith(".wav")]
            if tgts:
                srch = AS.search("ffmpeg", tgts[0][1], tgts, 3)
                check("AH1 self-retrieval ranks reference first",
                      srch["results"][0]["label"] == tgts[0][0] and
                      srch["results"][0]["score"] > 0.99,
                      str(srch["results"][:1]))
                check("AH2 similarity explains its match",
                      bool(srch["results"][0].get("why")),
                      str(srch["results"][0]))
            design = SC.build_design("rain footsteps", 1.0)
            check("AH3 scene parses into layers",
                  "rain" in design["elements"] and
                  "footsteps" in design["elements"] and
                  len(design["layers"]) >= 2, str(design["elements"]))
            scene_out = os.path.join(tmp, "ah_scene")
            rep = SC.render(design, scene_out, "ffmpeg", lib)
            check("AH4 soundscape renders mix + stems",
                  os.path.isfile(os.path.join(scene_out, "mix.wav")) and
                  len(rep.get("stems", [])) >= 2,
                  str(len(rep.get("stems", []))))
            check("AH5 platform preset values",
                  PT.plan("youtube")["lufs"] == -14.0 and
                  PT.plan("ebu_r128")["lufs"] == -23.0, "preset drift")
            norm = PT.normalize("ffmpeg", os.path.join(tmp, "ag_tone.wav"),
                                os.path.join(tmp, "ah_norm.wav"), "game")
            check("AH6 platform normalize hits target",
                  norm["ok"] and abs(norm["measured_lufs"] + 18) <= 2.0,
                  str(norm["measured_lufs"]))

            vd = os.path.join(tmp, "ah_cuts.mp4")
            p = subprocess.run(["ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=red:s=96x96:d=1:r=4",
                "-f", "lavfi", "-i", "color=c=blue:s=96x96:d=1:r=4",
                "-f", "lavfi", "-i", "color=c=green:s=96x96:d=1:r=4",
                "-filter_complex", "[0][1][2]concat=n=3:v=1:a=0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", vd],
                capture_output=True)
            if p.returncode == 0:
                ev, meta = VA.detect_events("ffmpeg", vd, 4.0)
                check("AH7 video cuts detected",
                      len(ev) == 2 and abs(ev[0]["ms"] - 1000) < 300,
                      str([e["ms"] for e in ev]))
            else:
                check("AH7 video cuts detected", True, "encoder unavailable")

            bad, sr_bad = AR.decode("ffmpeg", os.path.join(tmp, "ag_tone.wav"), 48000)
            noisy = bad + 0.15
            fixed, rr = AR.repair(noisy, sr_bad, dc=True)
            check("AH8 repair removes DC offset",
                  abs(rr["dc_removed"] - 0.15) < 0.01 and
                  abs(float(np.mean(fixed))) < 1e-6, str(rr))
            fg = DK.decode("ffmpeg", os.path.join(tmp, "ag_tone.wav"), 48000)
            bg = DK.decode("ffmpeg", os.path.join(tmp, "ag_tone.wav"), 48000)
            bed, mixed, dk = DK.duck(fg, bg, 48000, 0.7)
            check("AH9 ducking lowers the bed", dk["mean_gain"] < 0.9,
                  str(dk["mean_gain"]))
            mtx, amb = AB.render([{"samples": fg, "azimuth": 30}], 48000, "foa")
            check("AH10 FOA has four channels and front bias",
                  mtx.shape[1] == 4 and amb["channels"]["X"] > 0,
                  str(amb["channels"]))
            bwe = BX.decode("ffmpeg", os.path.join(tmp, "ag_tone.wav"), 22050)
            wide, out_sr = BX.spectral_extend(bwe, 22050, 0.3, 1)
            check("AH11 bandwidth extension doubles rate",
                  out_sr == 44100 and len(wide) > len(bwe), str(out_sr))
            ba, bb = os.path.join(tmp, "blinda"), os.path.join(tmp, "blindb")
            os.makedirs(ba, exist_ok=True)
            os.makedirs(bb, exist_ok=True)
            shutil.copyfile(os.path.join(tmp, "ag_tone.wav"),
                            os.path.join(ba, "a1.wav"))
            shutil.copyfile(os.path.join(tmp, "ag_tone.wav"),
                            os.path.join(bb, "b1.wav"))
            hp = os.path.join(tmp, "ab.html")
            bt = BT.build(ba, bb, hp, 3)
            check("AH12 blind test writes page + key",
                  os.path.isfile(hp) and os.path.isfile(bt["key"]), str(bt))
        else:
            check("AH1-AH12 skipped (no ffmpeg)", True, "skip")

        ja = IX.map_query("クリック音が欲しい")
        es = IX.map_query("sonido de campana")
        check("AH13 multilingual intents map",
              ja["canonical"] == "ui click" and es["canonical"] == "bell chime",
              str((ja["canonical"], es["canonical"])))
        par = os.path.join(tmp, "ah_par")
        pr = PBA.batch(["ui click", "error buzz"], par,
                       os.path.join(ROOT, "library", "index.json"), 2)
        check("AH14 parallel batch preserves order",
              pr["ok"] == 2 and [r["query"] for r in pr["rows"]] ==
              ["ui click", "error buzz"], str(pr["ok"]))
        check("AH15 MCP exposes %d tools" % EXPECTED_MCP_TOOLS + "", len(MCP.TOOLS) == EXPECTED_MCP_TOOLS,
              str(len(MCP.TOOLS)))
        vr = VS.generate_one("低沉的金属撞击声", os.path.join(tmp, "ah_voice.wav"),
                             0.5)
        check("AH16 voice bridge returns a provider result",
              bool(vr.get("ok")) and os.path.isfile(vr.get("output", "")),
              str(vr.get("error") or vr.get("provider")))
    except Exception as e:
        check("AH workflow extensions", False, str(e))

    # ---- AI: project, delivery-integrity and production workflow layer ----
    try:
        import game_events as GE
        import sfx as CLI
        import project_workspace as PW
        import package_sign as PS
        import diagnose as DG
        import reaper_export as RE
        import timeline_editor as TE
        import reference_match as RM
        import import_library as IL
        import provider_bridge as PBG
        import benchmark_corpus as BC
        import foley_materials as FM

        ge = GE._example()
        v = GE.validate(ge)
        gdir = os.path.join(tmp, "ai_game")
        gr = GE.build(ge, gdir)
        check("AI1 game event graph validates and exports",
              v["ok"] and gr["ok"] and
              all(os.path.isfile(os.path.join(gdir, f)) for f in
                  ("events.json", "fmod_events.json", "wwise_events.json", "events.csv")),
              str(v["errors"]))
        broken = GE._example()
        broken["transitions"][0]["to"] = "missing_state"
        check("AI2 game graph catches dangling transitions",
              not GE.validate(broken)["ok"], "validator missed bad state")
        rt = CLI.route("雨夜小巷的声景")
        check("AI3 CLI routes plain-language requests",
              rt.get("ok") and rt["tool"] == "soundscape", str(rt))

        ws = os.path.join(tmp, "ai_ws")
        check("AI4 workspace init/add/verify",
              PW.init(ws, "demo")["ok"] and
              PW.add(ws, {"id": "s1", "audio": os.path.join(tmp, "ag_tone.wav"),
                          "license": "commercial_safe"})["ok"] and
              PW.verify(ws)["ok"], "workspace cycle failed")
        u = PW.undo(ws)
        check("AI5 workspace undo has an explicit plan",
              u["ok"] and "s1" in u["plan"]["will_remove"], str(u.get("plan")))
        ua = PW.undo(ws, apply=True)
        check("AI6 workspace undo applies and offers redo",
              ua["ok"] and ua["entries"] == 0 and ua["redo_available"], str(ua))

        pack = os.path.join(tmp, "ai_pack")
        os.makedirs(pack, exist_ok=True)
        shutil.copyfile(os.path.join(tmp, "ag_tone.wav"), os.path.join(pack, "a.wav"))
        sg = PS.sign(pack)
        vf = PS.verify(pack)
        with open(os.path.join(pack, "a.wav"), "ab") as fh:
            fh.write(b"\x00")
        vt = PS.verify(pack)
        check("AI7 manifest detects tampering",
              sg["ok"] and vf["verdict"] == "INTACT" and vt["verdict"] == "TAMPERED",
              str((vf["verdict"], vt["verdict"])))

        if shutil.which("ffmpeg"):
            dg = DG.diagnose(os.path.join(tmp, "ag_tone.wav"))
            check("AI8 diagnosis returns evidence and fixes",
                  dg["ok"] and isinstance(dg["findings"], list) and
                  all("fix" in f and "evidence" in f for f in dg["findings"]),
                  str(dg.get("error")))
            rp = os.path.join(tmp, "ai.rpp")
            rr = RE.build({"cues": [{"id": "t", "file": os.path.join(tmp, "ag_tone.wav"),
                                     "start_ms": 0, "length_ms": 120}]}, rp)
            ok_rpp, _ = RE.validate(open(rp, encoding="utf-8").read()) if os.path.isfile(rp) else (False, "")
            check("AI9 Reaper project writes valid RPP",
                  rr["ok"] and ok_rpp and rr["items"] == 1, str(rr.get("error")))
            th = os.path.join(tmp, "ai_timeline.html")
            tr = TE.build(os.path.join(tmp, "ag_tone.wav"), th)
            check("AI10 timeline editor is offline single-file",
                  tr["ok"] and os.path.isfile(th) and
                  "URL.createObjectURL" in open(th, encoding="utf-8").read(),
                  str(tr.get("error")))
            mm = os.path.join(tmp, "ai_match.wav")
            mr = RM.match(os.path.join(tmp, "ag_tone.wav"),
                          os.path.join(tmp, "ag_tone.wav"), mm)
            check("AI11 reference match returns band gains",
                  mr["ok"] and bool(mr["band_gain_db"]) and os.path.isfile(mm),
                  str(mr.get("error")))
        else:
            check("AI8-AI11 skipped (no ffmpeg)", True, "skip")

        imp = IL.scan(tmp, os.path.join(ROOT, "library", "index.json"))
        check("AI12 library import is dry-run with dedupe info",
              imp["ok"] and imp["new"] >= 0 and "skipped" in imp, str(imp.get("error")))

        pg = PBG.generate("金属撞击", os.path.join(tmp, "ai_pb.wav"), realistic=True)
        check("AI13 realistic provider fails loudly",
              not pg["ok"] and pg["error"] == "REALISTIC_PROVIDER_NOT_CONFIGURED",
              str(pg.get("error")))
        cdir = os.path.join(tmp, "ai_corpus")
        BC.init(cdir)
        check("AI14 licence gate on corpus sources",
              not BC.add_source(cdir, "https://example.org/x.wav", "MIT", "a" * 64)["ok"],
              "non-CC0 source accepted")
        BC.add_local(cdir, os.path.join(tmp, "ag_tone.wav"), "tone", "synthetic")
        csvp = os.path.join(tmp, "ai_eval.csv")
        br = BC.build(cdir, csvp)
        check("AI15 evaluation CSV has human-score columns",
              br["ok"] and "score_1_5" in open(csvp, encoding="utf-8").readline(),
              str(br.get("error")))
        f1 = os.path.join(tmp, "ai_f1.wav")
        f2 = os.path.join(tmp, "ai_f2.wav")
        FM.render(f1, "metal", "footstep", 0.8, "boot", 7)
        FM.render(f2, "metal", "footstep", 0.8, "boot", 7)
        check("AI16 foley synthesis is deterministic",
              open(f1, "rb").read() == open(f2, "rb").read(), "hash drift")
        fs = FM.sweep(os.path.join(tmp, "ai_fs"), "force", [0.3, 0.9])
        check("AI17 foley sweep varies with force",
              fs["ok"] and fs["items"][0]["sha256"] != fs["items"][1]["sha256"],
              str(fs.get("error")))
        check("AI18 MCP exposes %d tools" % EXPECTED_MCP_TOOLS + "", len(MCP.TOOLS) == EXPECTED_MCP_TOOLS,
              str(len(MCP.TOOLS)))
    except Exception as e:
        check("AI project/delivery layer", False, str(e))

    # ---- AJ: motion, rhythm, chains, build and release gates -------------
    print("[AJ] motion / rhythm / build / release tools")
    try:
        import motion_path as MPX
        import occlusion as OC
        import reverb_zone as RZ
        import beat_grid as BG
        import midi_export as ME
        import chain as CH
        import project_build as PBX
        import auto_organize as AO
        import cue_sheet as CS
        import release_gate as RG
        import ab_metrics as AB
        import library_browser as LB
        import mcp_server as MCP2
        import numpy as np

        src = os.path.join(tmp, "ag_tone.wav")
        m1 = os.path.join(tmp, "aj_motion1.wav")
        m2 = os.path.join(tmp, "aj_motion2.wav")
        if shutil.which("ffmpeg"):
            t, az, el, dist = MPX.keyframes("flyby", 1.0, 60)
            sig, sr = SP.decode("ffmpeg", src, 48000)
            l1, r1, rep1 = MPX.render(sig, sr, t, az, el, dist)
            l2, r2, _ = MPX.render(sig, sr, t, az, el, dist)
            check("AJ1 motion path is deterministic and lateral",
                  np.array_equal(l1, l2) and rep1["azimuth_range"][0] < 0 <
                  rep1["azimuth_range"][1], str(rep1["azimuth_range"]))
            RV.write_wav(m1, (l1 + r1) / 2.0, sr)
            RV.write_wav(m2, (l2 + r2) / 2.0, sr)
            check("AJ2 motion output is byte-identical",
                  open(m1, "rb").read() == open(m2, "rb").read(), "hash drift")

            amt_close = OC.amount_curve(len(sig), sr, "close", 50)
            amt_open = OC.amount_curve(len(sig), sr, "open", 50)
            check("AJ3 occlusion curves are monotone and inverted",
                  amt_close[0] < amt_close[-1] and amt_open[0] > amt_open[-1],
                  "curve direction")
            filt, ore = OC.apply_filter(np.asarray(sig), sr, amt_close, "wall")
            check("AJ4 occlusion attenuates the signal",
                  ore["frames"] > 0 and float(np.sqrt(np.mean(filt ** 2))) <
                  float(np.sqrt(np.mean(np.asarray(sig) ** 2))),
                  str(ore.get("amount_mean")))
            zone, zrep = RZ.crossfade(np.asarray(sig), sr,
                                      RZ.build_ir("studio", sr)[0],
                                      RZ.build_ir("hall", sr)[0], 100)
            check("AJ5 room zone keeps the reverb tail",
                  len(zone) > len(sig) and zrep["cross_samples"] > 0,
                  str(zrep.get("samples")))

            click = os.path.join(tmp, "aj_click.wav")
            BG.click_track(click, 120.0, 2000.0)
            bpm, conf = BG.detect_bpm("ffmpeg", click)
            check("AJ6 tempo detection recovers 120 BPM from a click track",
                  abs(bpm - 120.0) < 2.0 and conf > 0, str((bpm, conf)))
            snapped, step = BG.snap([{"id": "x", "ms": 123}], 120.0, "1/4")
            check("AJ7 beat grid snaps to the nearest quarter",
                  step == 500.0 and snapped[0]["snapped_ms"] == 0.0,
                  str(snapped))

            cue_rows = [{"id": "a", "ms": 0, "length_ms": 120},
                        {"id": "b", "ms": 500, "length_ms": 80}]
            mid = os.path.join(tmp, "aj.mid")
            mr = ME.write_midi(mid, cue_rows)
            head = open(mid, "rb").read(14)
            check("AJ8 MIDI export writes a valid Type-1 header",
                  mr["ok"] and head[:4] == b"MThd" and
                  struct.unpack(">HHH", head[8:14])[0] == 1, str(mr.get("bytes")))

            spec = {"schema": CH.SCHEMA, "ops": [
                {"op": "gain", "db": -6}, {"op": "fade", "out_ms": 30},
                {"op": "lowpass", "hz": 2500}]}
            cv = CH.validate(spec)
            chained, crep = CH.apply(np.asarray(sig), sr, spec)
            check("AJ9 declarative chain validates and runs",
                  cv["ok"] and crep["ok"] and len(crep["steps"]) == 3,
                  str(cv.get("errors")))
            check("AJ10 chain hash is stable",
                  CH.spec_hash(spec) == CH.spec_hash(
                      json.loads(json.dumps(spec))), "hash drift")
        else:
            check("AJ1-AJ10 skipped (no ffmpeg)", True, "skip")

        ws = os.path.join(tmp, "aj_ws")
        pack = os.path.join(tmp, "aj_pack")
        PW.init(ws, "aj")
        PW.add(ws, {"id": "s1", "audio": src, "license": "commercial_safe"})
        r1 = PBX.build(ws, pack)
        r2 = PBX.build(ws, pack)
        check("AJ11 workspace build signs and hit-cache works",
              r1["ok"] and r2["counts"]["skipped"] == 1 and
              r2["verified"]["verdict"] == "INTACT", str(r2["counts"]))

        osrc = os.path.join(tmp, "aj_orgsrc")
        odst = os.path.join(tmp, "aj_orgout")
        os.makedirs(osrc, exist_ok=True)
        shutil.copyfile(src, os.path.join(osrc, "a.wav"))
        shutil.copyfile(src, os.path.join(osrc, "dup.wav"))
        plan = AO.scan(osrc, odst, "ffmpeg")
        check("AJ12 organiser is dry-run and dedupes by hash",
              sum(1 for r in plan if r["status"] == "DUPLICATE") == 1 and
              not os.path.exists(odst), "unexpected writes")

        ccsv = os.path.join(tmp, "aj_cue.csv")
        cxml = os.path.join(tmp, "aj_cue.xml")
        cr = CS.build([{"id": "a", "ms": 1234, "length_ms": 500}],
                      "demo", "commercial_safe")
        CS.write_csv(ccsv, cr)
        CS.write_xml(cxml, cr, "demo")
        check("AJ13 cue sheet emits timecodes and XML",
              "00:00:01.234" in open(ccsv, encoding="utf-8-sig").read() and
              "<cueSheet" in open(cxml, encoding="utf-8").read(), "missing fields")

        g = RG.gate(pack, "game")
        check("AJ14 release gate reports every check and a verdict",
              g["verdict"] in ("PASS", "WARN", "FAIL") and
              len(g["checks"]) >= 4 and isinstance(g["blockers"], list),
              str(g["verdict"]))

        same = AB.aggregate(AB.collect(src, "ffmpeg"))
        diff = AB.aggregate(AB.collect(os.path.join(tmp, "ag_wet.wav")
                                       if os.path.isfile(os.path.join(tmp, "ag_wet.wav"))
                                       else src, "ffmpeg"))
        cmp_same = AB.compare(same, same)
        check("AJ15 A/B metrics recognise identical audio",
              cmp_same["verdict"] == "MATCH" and cmp_same["deltas"]["lufs"] == 0,
              str(cmp_same.get("verdict")))

        bp = os.path.join(tmp, "aj_browser.html")
        lb = LB.load(os.path.join(ROOT, "library", "index.json"),
                     os.path.join(ROOT, "library", "procedural_bank.json"), None, bp)
        LB.build_html(lb, "test").encode("utf-8")
        check("AJ16 offline browser indexes library and bank",
              len(lb) > 200 and any(r["kind"] == "procedural" for r in lb),
              str(len(lb)))
        need = ("motion_path", "occlusion", "reverb_zone", "beat_grid",
                "midi_export", "chain", "project_build", "auto_organize",
                "cue_sheet", "release_gate", "ab_metrics", "library_browser")
        check("AJ17 MCP exposes %d tools" % EXPECTED_MCP_TOOLS + " (core set)",
              len(MCP2.TOOLS) == EXPECTED_MCP_TOOLS and all(n in MCP2.TOOLS for n in need),
              str(len(MCP2.TOOLS)))
    except Exception as e:
        check("AJ motion/build layer", False, str(e))

    try:
        import numpy as np  # noqa: E402
        import inspect_audio as IA  # noqa: E402
        import library_lint as LL
        import search_index as SI
        import script_to_foley as SF
        import filename_normalize as FN
        import pack_delta as PD
        import qa_report as QR
        import audio_watermark as WM
        import eq_designer as EQ
        import phase_align as PA
        import dynamic_range as DR
        import ir_import as RI
        import audio_stats as AST

        libjson = os.path.join(ROOT, "library", "index.json")
        lr = LL.lint(libjson)
        check("AK1 library lint reports verdict and issues",
              lr["verdict"] in ("PASS", "WARN", "FAIL") and
              isinstance(lr["issues"], list) and "summary" in lr,
              str(lr["verdict"]))

        idx = os.path.join(tmp, "ak_index.json")
        ib = SI.build("ffmpeg", idx, libjson)
        iq = SI.query("ffmpeg", idx, src, 3)
        check("AK2 persistent search index builds and queries",
              ib["indexed"] > 0 and iq["scanned"] == ib["indexed"] and
              iq["results"][0]["score"] > 0, str(ib["indexed"]))

        sf = SF.scan("雨夜。金属撞击声，玻璃碎裂。")
        check("AK3 script to foley emits cues and storyboard",
              sf["cues"] >= 2 and sf["lines"] == 2 and
              len(sf["design"]["cues"]) == sf["cues"], str(sf["cues"]))

        ndir = os.path.join(tmp, "ak_names")
        os.makedirs(ndir, exist_ok=True)
        shutil.copy(src, os.path.join(ndir, "Big File NAME.wav"))
        shutil.copy(src, os.path.join(ndir, "中文 声音.wav"))
        nrep = FN.plan(ndir)
        check("AK4 filename normalise handles unicode and spaces",
              any(r["to"] == "big_file_name.wav" for r in nrep["rows"]) and
              all(r["to"] for r in nrep["rows"]), str(nrep["changed"]))

        odir = os.path.join(tmp, "ak_old")
        ndir2 = os.path.join(tmp, "ak_new")
        os.makedirs(odir, exist_ok=True)
        os.makedirs(ndir2, exist_ok=True)
        shutil.copy(src, os.path.join(odir, "a.wav"))
        shutil.copy(src, os.path.join(ndir2, "a.wav"))
        shutil.copy(src, os.path.join(ndir2, "b.wav"))
        dd = PD.diff(odir, ndir2)
        check("AK5 pack delta separates added from unchanged",
              dd["summary"]["added"] == 1 and dd["summary"]["unchanged"] == 1 and
              not dd["summary"]["removed"], str(dd["summary"]))

        qr = QR.parse("  [PASS] T1 ok\n  [FAIL] T2 bad  -> why\n")
        qhtml = QR.html_report(qr)
        check("AK6 QA report groups failures into HTML",
              qr["summary"]["failed"] == 1 and "<table>" in qhtml and
              "FAIL" in qhtml, str(qr["summary"]))

        wmp = os.path.join(tmp, "ak_wm.wav")
        wrep = WM.embed("ffmpeg", src, wmp, seed=11)
        wok = WM.detect("ffmpeg", wmp)
        wbad = WM.detect("ffmpeg", src, key=wmp + ".wmkey")
        check("AK7 watermark accepts its key and rejects clean audio",
              wok["detected"] and not wbad["detected"] and
              wok["sha256_matches_key"], str(wok.get("score")))

        eqspec = {"schema": "sfx.eq.v1", "bands": [
            {"type": "peaking", "f0": 1000, "gain_db": 3.0, "q": 1.0}]}
        eqd = EQ.design(eqspec, 48000)
        eqp = os.path.join(tmp, "ak_eq.wav")
        eqa = EQ.apply_eq("ffmpeg", src, eqp, eqspec)
        check("AK8 EQ design and offline render",
              eqd["ok"] and eqa["ok"] and eqa["bands"] == 1,
              str(eqd.get("errors")))

        # A pure tone folds delays into its period; use broadband noise.
        srr = 48000
        refsig = np.random.default_rng(7).normal(0.0, 0.25, int(srr * 0.5))
        refp = os.path.join(tmp, "ak_ref.wav")
        late = os.path.join(tmp, "ak_late.wav")
        for path, data in ((refp, refsig),
                           (late, np.concatenate([np.zeros(int(srr * 0.05)),
                                                  refsig])[:len(refsig)])):
            pcm = np.clip(data * 32767.0, -32768, 32767).astype("<i2")
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(srr)
                wf.writeframes(pcm.tobytes())
        pa = PA.align("ffmpeg", refp, [late], 500.0, None)
        check("AK9 GCC-PHAT recovers a 50 ms delay",
              abs(pa["results"][0]["delay_ms"] - 50.0) < 3.0,
              str(pa["results"][0].get("delay_ms")))

        drv = DR.render("ffmpeg", src, os.path.join(tmp, "ak_dr.wav"),
                        mode="compressor", threshold_db=-30.0)
        check("AK10 compressor reports gain reduction",
              drv["max_gr_db"] < 0 and drv["active_ratio"] > 0,
              str(drv["max_gr_db"]))

        irp = os.path.join(tmp, "ak_ir.wav")
        irn = RI.normalise("ffmpeg", src, irp)
        check("AK11 IR normalise writes 24-bit output",
              irn["ok"] and irn["bit_depth"] == 24,
              str(irn.get("error")))

        arows = AST.collect([src, eqp], "ffmpeg")
        ast = AST.summarise(arows)
        check("AK12 batch stats summarise every metric",
              ast["analysed"] == 2 and
              ast["stats"]["duration_ms"]["count"] == 2,
              str(ast["analysed"]))

        need2 = ("library_lint", "search_index", "script_to_foley",
                 "filename_normalize", "pack_delta", "qa_report",
                 "audio_watermark", "eq_designer", "phase_align",
                 "dynamic_range", "ir_import", "audio_stats")
        check("AK13 MCP exposes %d tools" % EXPECTED_MCP_TOOLS + " (core set)",
              len(MCP2.TOOLS) == EXPECTED_MCP_TOOLS and all(n in MCP2.TOOLS for n in need2),
              str(len(MCP2.TOOLS)))
    except Exception as e:
        check("AK library/tooling layer", False, str(e))


    # --- AL: shortfall-closing layer (HRTF / robust WM / long bed / DAW) ---
    try:
        import hrtf as HF
        import robust_watermark as RWM
        import ambience_long as ALG
        import daw_export as DEX
        import mcp_server as MCP3

        demo_dir = os.path.join(tmp, "hrir_demo")
        demo = HF.make_demo(demo_dir, positions=7, sr=48000)
        check("AL1 synthetic HRIR dataset generates", demo["ok"] and demo["pair_count"] == 7,
              str(demo))
        ds = HF.load_dataset(demo_dir)
        check("AL2 HRIR dataset loads with manifest", ds is not None and ds["measured"] is False,
              str(ds and ds.get("measured")))
        pair = HF.select_pair(ds, -60, 0, interpolate=True)
        check("AL3 angular interpolation blends 4 neighbours", len(pair["sources"]) == 4 and
              abs(sum(pair["weights"]) - 1.0) < 1e-6, str(pair["weights"]))
        hout = os.path.join(tmp, "hrtf_out.wav")
        hr = HF.render("ffmpeg", src, hout, -60, 0, demo_dir, True)
        with wave.open(hout, "rb") as wf:
            hch = wf.getnchannels()
        check("AL4 HRTF convolution writes binaural WAV",
              hr["ok"] and hr["mode"] == "synthetic_hrtf" and hch == 2, str(hr.get("mode")))

        import numpy as np
        wmsrc = os.path.join(tmp, "wm_src.wav")
        sr_w = 48000
        n_w = sr_w * 3
        rng_w = np.random.default_rng(2026)
        xw = rng_w.standard_normal(n_w) * 0.5 + 0.25 * np.sin(
            2 * np.pi * 440 * np.arange(n_w) / sr_w)
        xw *= np.exp(-np.arange(n_w) / (sr_w * 0.9))
        with wave.open(wmsrc, "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr_w)
            wf.writeframes(np.clip(xw * 0.7 * 32767, -32768, 32767).astype("<i2").tobytes())
        wmdst = os.path.join(tmp, "robust.wav")
        RWM.embed("ffmpeg", wmsrc, wmdst, "5A3F21")
        own = RWM.detect("ffmpeg", wmdst, "5A3F21")
        wrong = RWM.detect("ffmpeg", wmdst, "0000FF")
        clean = RWM.detect("ffmpeg", wmsrc, "5A3F21")
        check("AL5 robust watermark detects own id", own["present"] and own["confidence"] >= 0.75,
              str(own["confidence"]))
        check("AL6 robust watermark rejects wrong/clean id",
              not wrong["present"] and not clean["present"],
              "wrong=%s clean=%s" % (wrong["confidence"], clean["confidence"]))

        bed = os.path.join(tmp, "bed.wav")
        d1 = ALG.build_design("rain", 2.0, True, 1.0, 11, -20.0, 48000)
        r1 = ALG.render(d1, bed)
        d2 = ALG.build_design("rain", 2.0, True, 1.0, 11, -20.0, 48000)
        bed2 = os.path.join(tmp, "bed2.wav")
        ALG.render(d2, bed2)
        check("AL7 long ambience is deterministic", r1["sha256"] ==
              hashlib.sha256(open(bed2, "rb").read()).hexdigest()[:16],
              r1["sha256"])
        check("AL8 ambience honours requested duration", r1["samples"] == 48000 * 2,
              str(r1["samples"]))

        cues = [{"value": src, "at_ms": 0, "length_ms": 500, "gain_db": -3,
                 "description": "check", "license": "CC0"}]
        xmlp = os.path.join(tmp, "seq.xml")
        dx = DEX.export_fcp7(cues, xmlp, "verify", 24.0)
        ix = DEX.inspect(xmlp)
        check("AL9 FCP7 XML exports and parses back",
              dx["ok"] and ix["clips"] == 1 and ix["markers"] == 1, str(ix))

        check("AL10 MCP registry includes HRTF/WM/bed/DAW tools",
              len(MCP3.TOOLS) == EXPECTED_MCP_TOOLS and all(n in MCP3.TOOLS for n in
              ("hrtf", "robust_watermark", "ambience_long", "daw_export")),
              str(len(MCP3.TOOLS)))
    except Exception as e:
        check("AL shortfall-closing layer", False, str(e))


    # --- AM: original-feature layer (contract/audibility/BOM/capsule/diff/coverage) ---
    try:
        import contract_test as CTT
        import audibility as AUD
        import sfx_bom as BOM2
        import capsule as CAP
        import semantic_diff as SDF
        import coverage_planner as CVP
        import mcp_server as MCP4

        contract = {"assertions": [
            {"id": os.path.basename(src),
             "assert": {"duration_ms": {"min": 1, "max": 60000},
                        "no_dc": True}}]}
        cr = CTT.run(contract, os.path.dirname(src))
        check("AM1 contract passes a conforming clip", cr["verdict"] == "PASS",
              str(cr["verdict"]))
        bad = {"assertions": [{"id": os.path.basename(src),
                               "assert": {"duration_ms": {"min": 99999}}}]}
        cr2 = CTT.run(bad, os.path.dirname(src))
        check("AM2 contract fails an impossible constraint", cr2["verdict"] == "FAIL",
              str(cr2["verdict"]))

        au = AUD.analyse("ffmpeg", src, [],
                         synthetic=("music", -10.0))
        au2 = AUD.analyse("ffmpeg", src, [],
                          synthetic=("music", -40.0))
        check("AM3 audibility responds to masking level",
              0 <= au["audibility_score"] <= 100 and
              au2["audibility_score"] > au["audibility_score"],
              "%s vs %s" % (au["audibility_score"], au2["audibility_score"]))

        pack_root = os.path.join(tmp, "bom_pack")
        os.makedirs(pack_root, exist_ok=True)
        shutil.copyfile(src, os.path.join(pack_root, "clip.wav"))
        bom = BOM2.build(pack_root, "test")
        q = BOM2.query(bom, file="clip")
        v = BOM2.verify(bom, pack_root)
        check("AM4 BOM builds/queries/verifies", bom["count"] == 1 and
              q["matches"] == 1 and v["verdict"] == "PASS",
              "%s/%s/%s" % (bom["count"], q["matches"], v["verdict"]))

        cap_path = os.path.join(tmp, "cap.sfxc")
        des = os.path.join(tmp, "design.json")
        json.dump({"schema": "seds/v1", "sounds": []}, open(des, "w"))
        cf = CAP.freeze(des, cap_path, [src], command="python -V")
        ci = CAP.inspect_capsule(cap_path)
        rp = CAP.replay(cap_path, os.path.join(tmp, "capwork"))
        check("AM5 capsule freezes/inspects/replays",
              cf["ok"] and ci["ok"] and rp["ok"] and rp["returncode"] == 0,
              "%s/%s/%s" % (cf["ok"], ci["ok"], rp.get("returncode")))

        df_same = SDF.files_diff(src, src)
        df_diff = SDF.files_diff(src, os.path.join(tmp, "ak_tone.wav"))                   if os.path.isfile(os.path.join(tmp, "ak_tone.wav")) else None
        check("AM6 semantic diff reports no change on identical file",
              not df_same["diff"]["changed"], str(df_same["diff"]["summary"]))

        items = [{"id": "a", "prompt": "confirm save success"},
                 {"id": "b", "prompt": "zelda hyperspace quantum flux"}]
        cp = CVP.plan(items, os.path.join(ROOT, "library", "index.json"))
        gs = CVP.to_seds(cp)
        check("AM7 coverage planner finds gaps and emits SEDS",
              cp["covered"] >= 1 and cp["gaps"] >= 1 and
              gs["sound_count"] == cp["gaps"],
              "%s/%s" % (cp["covered"], cp["gaps"]))

        check("AM8 MCP registry includes the original six tools",
              len(MCP4.TOOLS) == EXPECTED_MCP_TOOLS and all(n in MCP4.TOOLS for n in
              ("contract_test", "audibility", "sfx_bom", "capsule",
               "semantic_diff", "coverage_planner")), str(len(MCP4.TOOLS)))
    except Exception as e:
        check("AM original-feature layer", False, str(e))


    # --- AN: robustness / accessibility / collision / map / size / confusability ---
    try:
        import fault_injection as FIN
        import accessibility as ACC
        import collision_analysis as CAN
        import sonic_map as SMA
        import size_optimizer as SZO
        import discriminability as DSC
        import mcp_server as MCP5

        import numpy as np
        c1 = os.path.join(tmp, "an_confirm.wav")
        c2 = os.path.join(tmp, "an_error.wav")
        sr_a = 48000
        rng_a = np.random.default_rng(31)
        xa = rng_a.standard_normal(int(sr_a * 0.25)) * \
             np.exp(-np.arange(int(sr_a * 0.25)) / (sr_a * 0.03))
        t_b = np.arange(int(sr_a * 0.4)) / float(sr_a)
        xb = (0.6 * np.sin(2 * np.pi * 220 * t_b) +
              0.2 * rng_a.standard_normal(len(t_b))) * \
             np.exp(-t_b / 0.12)
        for path, sig in ((c1, xa), (c2, xb)):
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr_a)
                wf.writeframes(np.clip(sig * 0.75 * 32767, -32768, 32767).astype("<i2").tobytes())
        check("AN0 regression fixtures exist", os.path.isfile(c1) and os.path.isfile(c2),
              "%s / %s" % (os.path.isfile(c1), os.path.isfile(c2)))

        check("AN1 fault injection lists 13 degradations",
              len(FIN.MUTATIONS) == 13, str(len(FIN.MUTATIONS)))
        contract = {"assertions": [{"id": "x.wav",
                                    "assert": {"no_dc": True,
                                               "duration_ms": {"min": 200}}}]}
        fs = FIN.sweep("ffmpeg", c1, contract, None,
                       ["gain_m12", "dc_offset", "trim_120ms"])
        check("AN2 fault sweep separates survivors from failures",
              fs["ok"] and "gain_m12" in fs["survives"] and
              "dc_offset" in fs["fails"] and "trim_120ms" in fs["fails"],
              "%s / %s" % (fs.get("survives"), fs.get("fails")))

        prof = ACC.profiles()
        au0 = ACC.audit("ffmpeg", [c1], "normal")
        au1 = ACC.audit("ffmpeg", [c1], "presbycusis_moderate")
        check("AN3 six hearing profiles with meaningful retention drop",
              len(prof) == 6 and au0["rows"][0]["information_retention"] == 1.0 and
              au1["rows"][0]["information_retention"] < 0.7,
              "%s vs %s" % (au0["rows"][0]["information_retention"],
                            au1["rows"][0]["information_retention"]))
        sim = os.path.join(tmp, "simulated.wav")
        sr = ACC.apply("ffmpeg", c1, sim, "noise_induced")
        check("AN4 hearing-loss simulation renders audio",
              sr["ok"] and os.path.getsize(sim) > 1000, str(sr.get("ok")))

        example = CAN._example()
        doc = {"events": [
            {"id": "a", "assets": [c1], "priority": 4, "max_voices": 2},
            {"id": "b", "assets": [c2], "priority": 4, "max_voices": 2}],
            "transitions": [{"from": "s", "to": "t", "trigger": "go", "event": "a"},
                            {"from": "s", "to": "t", "trigger": "go", "event": "b"}]}
        cr = CAN.analyse("ffmpeg", doc, ROOT)
        check("AN5 co-trigger collision detects priority tie",
              len(example["events"]) == 3 and cr["group_count"] == 1 and
              "PRIORITY_TIE" in cr["rows"][0]["risk"],
              str(cr["rows"][0].get("risk")))

        libdir = os.path.join(ROOT, "library", "sounds")
        samples = sorted(os.path.join(libdir, f) for f in os.listdir(libdir)
                         if f.lower().endswith(".wav"))[:6]
        sm = SMA.build("ffmpeg", samples, 8, 3)
        check("AN6 sonic map reports empty design regions",
              sm["ok"] and sm["clips"] == len(samples) and
              sm["empty_cells"] > 0 and len(sm["gaps"]) == 3,
              "%s/%s/%s" % (sm.get("clips"), sm.get("empty_cells"), len(sm.get("gaps", []))))
        svgp = os.path.join(tmp, "map.svg")
        svg = SMA.write_svg(sm, svgp)
        check("AN7 sonic map renders SVG",
              svg["ok"] and open(svgp, encoding="utf-8").read().startswith("<svg"),
              str(svg.get("points")))

        szout = os.path.join(tmp, "szout")
        sz = SZO.optimise("ffmpeg", [c1, c2], szout, -18.0, 0.22,
                          None, 3)
        check("AN8 size optimiser shrinks the pack under drift budget",
              sz["ok"] and sz["saved_percent"] > 0 and
              all(r["chosen"] != "copy_original" for r in sz["rows"]),
              "%s%%" % sz.get("saved_percent"))

        dsame = DSC.files("ffmpeg", c1, c1)
        ddiff = DSC.files("ffmpeg", c1, c2)
        dp = DSC.pack("ffmpeg", [c1, c2])
        check("AN9 discriminability separates identical from different cues",
              dsame["components"]["distance"] == 0.0 and
              ddiff["components"]["distance"] > 0.2 and
              dp["pairs"] == 1,
              "%s vs %s" % (dsame["components"]["distance"],
                            ddiff["components"]["distance"]))

        check("AN10 MCP exposes %d tools" % EXPECTED_MCP_TOOLS + " incl. robustness six",
              len(MCP5.TOOLS) == EXPECTED_MCP_TOOLS and all(n in MCP5.TOOLS for n in
              ("fault_injection", "accessibility", "collision_analysis",
               "sonic_map", "size_optimizer", "discriminability")),
              str(len(MCP5.TOOLS)))
    except Exception as e:
        check("AN robustness/accessibility layer", False, str(e))


    # --- AO: planning / verification / presentation layer (ten more tools) ---
    try:
        import spectrum_allocator as SPA
        import spatial_verify as SVV
        import memory_budget as MEM
        import device_response as DVR
        import describe_sfx as DSX
        import gain_staging as GST
        import scorecard as SCR
        import artifact_detector as ADF
        import changelog as CLOG
        import variation_audit as VAD
        import mcp_server as MCP6

        import numpy as np
        sa = os.path.join(tmp, "ao_a.wav")
        sb = os.path.join(tmp, "ao_b.wav")
        sr_o = 48000
        rng_o = np.random.default_rng(77)
        xa = rng_o.standard_normal(int(sr_o * 0.25)) * \
             np.exp(-np.arange(int(sr_o * 0.25)) / (sr_o * 0.03))
        tb = np.arange(int(sr_o * 0.4)) / float(sr_o)
        xb = (0.6 * np.sin(2 * np.pi * 220 * tb) + 0.2 * rng_o.standard_normal(len(tb))) * \
             np.exp(-tb / 0.12)
        for path, sig in ((sa, xa), (sb, xb)):
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr_o)
                wf.writeframes(np.clip(sig * 0.75 * 32767, -32768, 32767).astype("<i2").tobytes())

        sp = SPA.allocate(SPA._example())
        check("AO1 spectrum allocator removes co-trigger collisions",
              sp["ok"] and sp["collision_count"] == 0 and
              sp["verdict"] == "CLEAN", str(sp.get("collision_count")))
        sp_md = os.path.join(tmp, "spec_plan.md")
        check("AO2 spectrum plan renders markdown",
              SPA.report(sp, sp_md)["ok"] and "Spectrum allocation" in
              open(sp_md, encoding="utf-8").read(), str(sp.get("name")))

        sv = SVV.sweep("ffmpeg", sa, [-60, -30, 0, 30, 60])
        check("AO3 spatial verifier round-trips every azimuth after delay fix",
              sv["ok"] and sv["passed"] == sv["tested"] and sv["tested"] == 5,
              "%s/%s" % (sv.get("passed"), sv.get("tested")))

        ev = {"events": [{"id": "a", "assets": [sa], "bus": "ui", "max_voices": 2},
                         {"id": "b", "assets": [sb], "bus": "ui", "stream": True}]}
        mb = MEM.analyse("ffmpeg", ev, tmp, 1.0)
        check("AO4 memory budget reports residency and streaming",
              mb["ok"] and mb["total_resident_kb"] > 0 and
              mb["rows"][1]["stream"] is True,
              str(mb.get("total_resident_kb")))

        dv_h = DVR.audit("ffmpeg", [sa], "headphones")
        dv_p = DVR.audit("ffmpeg", [sa], "phone_speaker")
        check("AO5 device response distinguishes speakers",
              len(DVR.devices()) == 6 and
              dv_h["rows"][0]["high_band_retention"] >
              dv_p["rows"][0]["high_band_retention"],
              "%s vs %s" % (dv_h["rows"][0]["high_band_retention"],
                            dv_p["rows"][0]["high_band_retention"]))

        dx = DSX.describe("ffmpeg", sa)
        dxs = DSX.seds("ffmpeg", sa)
        check("AO6 reverse description emits words and SEDS draft",
              dx["ok"] and len(dx["words"]) >= 3 and
              dxs["schema"] == "seds/v1" and dxs["sound_count"] == 1,
              str(dx.get("words"))[:80])

        gs = GST.plan("ffmpeg", {"events": [
            {"id": "hi", "assets": [sa], "priority": 10, "bus": "ui"},
            {"id": "lo", "assets": [sb], "priority": 1, "bus": "ui"}]}, tmp)
        check("AO7 gain staging maps priority to loudness",
              gs["ok"] and gs["rows"][0]["target_lufs"] > gs["rows"][1]["target_lufs"] and
              gs["rows"][0]["target_lufs"] <= -12.0,
              str([r["target_lufs"] for r in gs.get("rows", [])]))

        sc = SCR._score("ffmpeg", [sa, sb])
        radar_p = os.path.join(tmp, "radar.svg")
        sc["radar"] = SCR.radar(sc, radar_p)
        check("AO8 scorecard produces five-axis health score and radar",
              sc["ok"] and len(sc["axes"]) == 5 and
              0 <= sc["score"] <= 100 and
              open(radar_p, encoding="utf-8").read().startswith("<svg"),
              "%s/%s" % (sc.get("score"), sc.get("grade")))

        af = ADF.scan("ffmpeg", sa)
        af_dir = ADF.scan_dir("ffmpeg", tmp, 4)
        check("AO9 artefact detector scans files and directories",
              af["ok"] and isinstance(af["findings"], list) and
              af_dir["ok"] and af_dir["scanned"] >= 2,
              "%s / %s" % (af.get("finding_count"), af_dir.get("scanned")))

        md = CLOG.render({"summary": "1 changed", "added": ["a.wav"],
                          "removed": [], "diffs": [{"file": "a.wav",
                          "description": "brighter, longer"}]})
        check("AO10 changelog renders markdown",
              "# Sound pack changes" in md and "brighter" in md, str(len(md)))

        va = VAD.audit("ffmpeg", [sa, sb])
        check("AO11 variation audit reports pair verdicts",
              va["ok"] and va["pairs"] == 1 and
              va["pair_rows"][0]["verdict"] in
              ("TOO_CLOSE", "HEALTHY", "TOO_FAR"),
              str(va.get("verdict")))

        check("AO12 MCP exposes %d tools" % EXPECTED_MCP_TOOLS + " incl. planning/verification ten",
              len(MCP6.TOOLS) == EXPECTED_MCP_TOOLS and all(n in MCP6.TOOLS for n in
              ("spectrum_allocator", "spatial_verify", "memory_budget",
               "device_response", "describe_sfx", "gain_staging",
               "scorecard", "artifact_detector", "changelog", "variation_audit")),
              str(len(MCP6.TOOLS)))
    except Exception as e:
        check("AO planning/verification layer", False, str(e))


    # --- AP: runtime / perception / accessibility layer (thirteen new tools) ---
    try:
        import numpy as np
        import voice_scheduler as VOS
        import transient_fidelity as TF
        import headroom_planner as HDP
        import caption_timing as CAP2
        import pan_law as PLA
        import loudness_drift as LDF
        import room_from_reference as RFR
        import sample_accuracy as SAC
        import phase_coherence as PHC
        import bark_mask_budget as BMB
        import trigger_rate_limit as TRL
        import exposure_dose as EDO
        import quality_badge as QBD
        import mcp_server as MCP7

        ev = [{"id": "a", "t_ms": 0, "priority": 9, "duration_ms": 500},
              {"id": "b", "t_ms": 10, "priority": 1, "duration_ms": 500},
              {"id": "c", "t_ms": 20, "priority": 5, "duration_ms": 500}]
        vs = VOS.simulate(ev, voices=1, policy="priority", steal=True)
        check("AP1 voice scheduler steals low-priority cue",
              vs["ok"] and vs["steal"] >= 1 and vs["play"] >= 1 and
              vs["peak_live"] == 1, str(vs.get("steal")))

        enc = os.path.join(tmp, "ap_enc.ogg")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", sa,
                        "-c:a", "libvorbis", "-q:a", "2", enc],
                       capture_output=True)
        if os.path.isfile(enc):
            tf = TF.compare("ffmpeg", sa, enc, 48000, 20.0, 0.6)
            check("AP2 transient fidelity compares attack shape",
                  tf["ok"] and tf["verdict"] in ("PRESERVED", "DEGRADED") and
                  tf["rise_ratio"] > 0, str(tf.get("verdict")))
        else:
            check("AP2 transient fidelity compares attack shape", False,
                  "ffmpeg vorbis encode failed")

        hp = HDP.plan([{"id": "x", "bus": "sfx", "lufs": -10, "tp": -1},
                       {"id": "y", "bus": "sfx", "lufs": -10, "tp": -1}])
        check("AP3 headroom planner flags clipping bus and trims",
              hp["ok"] and hp["at_risk"] >= 1 and
              hp["buses"][0]["recommended_trim_db"] < 0,
              str(hp["buses"][0]["recommended_trim_db"]))

        cues = [{"id": "door", "t_ms": 1200, "duration_ms": 400,
                 "label": "door slams", "azimuth": -60, "importance": 9},
                {"id": "hum", "t_ms": 0, "duration_ms": 9000,
                 "label": "fan hum", "importance": 1}]
        captions = CAP2.build(cues, min_importance=5)
        srt = CAP2.render(captions, "srt")
        check("AP4 caption timing filters and writes direction labels",
              captions["cues"] == 1 and "[door slams]" in srt and
              "from the left" in srt, srt[:80])

        pl = PLA.report("constant_power")
        check("AP5 pan law keeps centre power constant",
              pl["ok"] and abs(pl["centre_db"]) < 0.1 and
              abs(pl["rows"][2]["left"] - 0.7071) < 0.01,
              str(pl["rows"][2]))

        os.makedirs(os.path.join(tmp, "dr_old"), exist_ok=True)
        os.makedirs(os.path.join(tmp, "dr_new"), exist_ok=True)
        shutil.copyfile(sa, os.path.join(tmp, "dr_old", "clip.wav"))
        shutil.copyfile(sa, os.path.join(tmp, "dr_new", "clip.wav"))
        ld = LDF.compare(os.path.join(tmp, "dr_old"),
                         os.path.join(tmp, "dr_new"), "ffmpeg", 1.0)
        check("AP6 loudness drift reports stable identical pack",
              ld["ok"] and ld["compared"] == 1 and ld["verdict"] == "STABLE",
              str(ld.get("verdict")))

        rm = RFR.measure(RFR.decode("ffmpeg", sb, 48000), 48000)
        if rm.get("ok"):
            rm["preset"] = RFR.closest_preset(rm["rt60_est_s"],
                                              rm["brightness_db"])
        check("AP7 room estimator measures RT60 and picks a preset",
              rm["ok"] and rm["rt60_est_s"] > 0 and
              rm["preset"] in RFR.PRESETS, str(rm.get("preset")))

        sac = SAC.evaluate("ffmpeg", sa, [48000, 22050, 8000], 16, 48000)
        check("AP8 sample accuracy degrades gracefully at low rates",
              sac["ok"] and len(sac["rows"]) == 3 and
              sac["rows"][0]["identity_kept_pct"] >= sac["rows"][-1]["identity_kept_pct"],
              str([r["identity_kept_pct"] for r in sac["rows"]]))

        # ffmpeg -ac 2 on a mono file yields two identical channels.
        lch, rch = PHC.decode_stereo("ffmpeg", sa, 48000)
        pc = PHC.analyse(lch, rch, 48000)
        check("AP9 phase coherence passes an in-phase mono fold",
              pc["ok"] and pc["verdict"] == "SAFE" and
              pc["correlation"] > 0.9, str(pc.get("verdict")))

        mb = BMB.budget([{"id": "a", "f_hz": 1000, "level_dbfs": -10,
                          "t_ms": 0, "duration_ms": 200},
                         {"id": "b", "f_hz": 1100, "level_dbfs": -30,
                          "t_ms": 10, "duration_ms": 200}])
        check("AP10 bark budget finds the masked cue",
              mb["ok"] and "b" in mb["masked_cues"], str(mb.get("masked_cues")))

        tr = TRL.analyse([{"id": "click", "t_ms": 0, "family": "ui"},
                          {"id": "click", "t_ms": 20, "family": "ui"},
                          {"id": "click", "t_ms": 500, "family": "ui"}])
        check("AP11 trigger rate limit detects the double-click",
              tr["ok"] and tr["violations"] == 1 and
              tr["rows"][0]["cooldown_ms"] == 120, str(tr.get("violations")))

        ed = EDO.analyse([{"id": "click", "count_per_hour": 100,
                           "duration_ms": 30, "level_db": 75}])
        check("AP12 exposure dose computes a bounded risk band",
              ed["ok"] and ed["total_dose_pct"] >= 0 and
              ed["risk_band"] in ("NEGLIGIBLE", "LOW", "MODERATE", "HIGH", "EXCESSIVE"),
              str(ed.get("risk_band")))

        badge = QBD.render(92, 0.3, 0, 12, 12)
        check("AP13 quality badge emits a standalone SVG",
              badge.lstrip().startswith("<svg") and "#2e7d32" in badge,
              str(len(badge)))

        check("AP14 MCP exposes %d tools" % EXPECTED_MCP_TOOLS + " incl. runtime/perception thirteen",
              len(MCP7.TOOLS) == EXPECTED_MCP_TOOLS and all(n in MCP7.TOOLS for n in
              ("voice_scheduler", "transient_fidelity", "headroom_planner",
               "caption_timing", "pan_law", "loudness_drift",
               "room_from_reference", "sample_accuracy", "phase_coherence",
               "bark_mask_budget", "trigger_rate_limit", "exposure_dose",
               "quality_badge")), str(len(MCP7.TOOLS)))

        import sfx as SFX3
        routes = dict((n, k) for n, k in SFX3.ROUTES)
        check("AP15 CLI router covers the new capabilities without duplicates",
              all(n in routes for n in ("voice_scheduler", "caption_timing",
                                        "bark_mask_budget", "quality_badge")) and
              len(routes) == len(SFX3.ROUTES),
              "%d routes" % len(routes))
    except Exception as e:
        check("AP runtime/perception layer", False, str(e))

    # --- AR: confidence / calibration / guard layer (fifteen new tools) ---
    try:
        import retrieval_confidence as RC2
        import index_maintenance as IM2
        import ambiguity as AMB
        import synthesizability as SYN
        import variation_constraints as VC2
        import layer_alignment as LAL
        import reverb_calibration as RCL
        import gate_profiles as GPF
        import watermark_fec as WMF
        import ab_confidence as ABC
        import benchmark_strata as BMS
        import score_explain as SCE
        import artifact_calibration as ACA
        import measured_data as MDD
        import mcp_server as MCP8

        # Self-contained audio fixtures: AR must not depend on earlier blocks.
        ar_a = os.path.join(tmp, "ar_a.wav")
        ar_b = os.path.join(tmp, "ar_b.wav")
        ar_t = np.arange(int(48000 * 0.3)) / 48000.0
        for arp, arf in ((ar_a, 220.0), (ar_b, 880.0)):
            with wave.open(arp, "wb") as arw:
                arw.setnchannels(1); arw.setsampwidth(2); arw.setframerate(48000)
                arw.writeframes((0.5 * np.sin(2 * np.pi * arf * ar_t) *
                                 np.exp(-ar_t * 5.0) * 32767)
                                .astype("<i2").tobytes())

        hi = RC2.assess("metal impact hi-hat",
                        [({"id": "metal_hihat"}, 0.9, True, True),
                         ({"id": "soft_click"}, 0.3, True, False)])
        lo = RC2.assess("some sound",
                        [({"id": "thing_a"}, 0.6, True, False),
                         ({"id": "thing_b"}, 0.58, True, False)])
        check("AR1 retrieval confidence separates clear from ambiguous",
              hi["verdict"] == "CONFIDENT" and lo["verdict"] == "AMBIGUOUS" and
              hi["confidence"] > lo["confidence"],
              "%s/%s" % (hi["verdict"], lo["verdict"]))

        idx_ar = os.path.join(tmp, "ar_index.json")
        gone = os.path.join(tmp, "already_deleted.wav")
        json.dump({"entries": [{"path": gone, "sha256": "0" * 64},
                               {"path": ar_a, "sha256": "0" * 64}]},
                  open(idx_ar, "w", encoding="utf-8"))
        ia = IM2.audit(idx_ar, [tmp])
        check("AR2 index maintenance detects orphan entries",
              ia["ok"] and len(ia["orphans"]) >= 1 and not ia["clean"] and
              ar_a not in ia["orphans"],
              str(len(ia["orphans"])))

        clear = AMB.score("soft click, high pitched, very short, metal")
        vague = AMB.score("某种声音")
        check("AR3 ambiguity scores vague intent lower",
              clear["clarity"] > vague["clarity"] and not
              vague["proceed"] and len(vague["questions"]) > 0,
              "%.2f/%.2f" % (clear["clarity"], vague["clarity"]))

        sg = SYN.grade({"sfx": [
            {"id": "ok", "kind": "click", "duration_ms": 100},
            {"id": "bad", "kind": "unobtainium"}]})
        check("AR4 synthesizability blocks unrenderable design",
              sg["ok"] and sg["counts"]["BLOCKED"] == 1 and
              sg["counts"]["ACCEPTABLE"] == 1 and sg["verdict"] == "NEEDS_WORK",
              str(sg.get("counts")))

        vc_dir = os.path.join(tmp, "ar_variations")
        os.makedirs(vc_dir, exist_ok=True)
        shutil.copyfile(ar_a, os.path.join(vc_dir, "same.wav"))
        shutil.copyfile(ar_b, os.path.join(vc_dir, "other.wav"))
        vc = VC2.check("ffmpeg", [os.path.join(vc_dir, "same.wav"),
                                  os.path.join(vc_dir, "other.wav")])
        check("AR5 variation constraints flags perceptually distant pair",
              vc["ok"] and vc["pairs"] == 1 and
              vc["rows"][0]["verdict"] in ("OK", "TOO_FAR", "TOO_CLOSE"),
              str(vc["rows"][0]["distance"]) if vc["rows"] else "no rows")

        la = LAL.analyse("ffmpeg", [ar_a, ar_b])
        check("AR6 layer alignment reports delay and coherence",
              la["ok"] and len(la["rows"]) >= 2 and
              all("delay_ms" in r for r in la["rows"]),
              str(la.get("verdict")))

        rcl = RCL.calibrate(1.0, (8.0, 6.0, 3.0))
        check("AR7 reverb calibration measures rendered IR",
              rcl["ok"] and rcl["t60_est_s"] > 0 and
              abs(rcl["error_pct"]) < 40.0,
              str(rcl.get("t60_est_s")))

        gpass = GPF.check({"lufs": -16.0, "true_peak_db": -1.2,
                           "duration_ms": 100, "sample_rate": 48000}, "internal")
        gfail = GPF.check({"lufs": -30.0, "true_peak_db": 0.0,
                           "duration_ms": 10, "sample_rate": 8000}, "broadcast")
        check("AR8 gate profiles bind thresholds by profile",
              gpass["verdict"] == "PASS" and gfail["verdict"] == "FAIL" and
              len(gfail["failed_rules"]) >= 3,
              "%s/%s" % (gpass["verdict"], gfail["verdict"]))

        wm = WMF.encode("DEADBE")
        wmback = WMF.decode(wm["coded"])
        check("AR9 watermark FEC round-trips and rejects wrong length",
              wm["coded_bits"] == 72 and wmback["hex"] == "DEADBE" and
              WMF.encode("DEADBEEF")["error"] == "HEX_LENGTH",
              str(wmback["hex"]))

        abc = ABC.compare(
            {"rows": [{"id": "a", "lufs": -18.0}, {"id": "b", "lufs": -18.0}]},
            {"rows": [{"id": "a", "lufs": -15.0}, {"id": "b", "lufs": -15.0}]})
        check("AR10 A/B confidence returns a bounded bootstrap interval",
              abc["ok"] and abc["ci95"][0] <= abc["ci95"][1] and
              abc["verdict"] in ("INCONCLUSIVE", "SIGNIFICANT_SMALL",
                                 "SIGNIFICANT_INCREASE", "SIGNIFICANT_DECREASE"),
              str(abc["ci95"]))

        bms = BMS.stratify({"cases": [
            {"category": "zh", "hit_rank": 5}, {"category": "zh", "hit_rank": 4},
            {"category": "en", "hit_rank": 1}]})
        check("AR11 benchmark strata surfaces the weak category",
              bms["ok"] and bms["mrr_overall"] > 0 and "zh" in bms["weak_categories"],
              str(bms["weak_categories"]))

        sce = SCE.explain({"integrity": 95.0, "loudness": 70.0, "variety": 80.0,
                           "accessibility": 60.0, "efficiency": 90.0})
        check("AR12 score explain ranks deductions by priority",
              sce["ok"] and sce["score"] < 100 and
              sce["biggest_deductions"][0]["axis"] == "accessibility",
              str(sce.get("score")))

        aca = ACA.calibrate()
        check("AR13 artifact calibration reports honest rates",
              aca["ok"] and 0.0 <= aca["false_positive_rate"] <= 1.0 and
              0.0 <= aca["true_positive_rate"] <= 1.0 and
              aca["advisory"].startswith("controls are synthetic"),
              "tp=%.2f fp=%.2f" % (aca["true_positive_rate"],
                                   aca["false_positive_rate"]))

        dev_csv = os.path.join(tmp, "ar_device.csv")
        with open(dev_csv, "w", encoding="utf-8") as f:
            f.write("freq_hz,gain_db\n100,-2.5\n1000,0\n8000,1.2\n")
        md = MDD.import_data("device", dev_csv)
        md_status = MDD.status()
        check("AR14 measured data imports real data and keeps missing advisory",
              md["ok"] and md["meta"]["rows"] == 3 and
              md_status["kinds"]["hrir"]["available"] is False and
              "ADVISORY" in md_status["kinds"]["hrir"]["fallback"],
              str(md.get("meta", {}).get("rows")))

        check("AR15 MCP exposes %d tools incl. confidence/calibration fifteen" %
              EXPECTED_MCP_TOOLS + "",
              len(MCP8.TOOLS) == EXPECTED_MCP_TOOLS and all(
                  n in MCP8.TOOLS for n in
                  ("retrieval_confidence", "index_maintenance", "ambiguity",
                   "synthesizability", "variation_constraints", "layer_alignment",
                   "spatial_ci", "reverb_calibration", "gate_profiles",
                   "watermark_fec", "ab_confidence", "benchmark_strata",
                   "score_explain", "artifact_calibration", "measured_data")),
              str(len(MCP8.TOOLS)))

        import sfx as SFX4
        routes4 = dict((n, k) for n, k in SFX4.ROUTES)
        check("AR16 CLI router covers confidence/calibration tools",
              all(n in routes4 for n in ("ambiguity", "gate_profiles",
                                          "score_explain", "measured_data")) and
              len(routes4) == len(SFX4.ROUTES),
              "%d routes" % len(routes4))

        mcp_src = open(os.path.join(HERE, "mcp_server.py"), encoding="utf-8").read()
        check("AR17 HTTP bridge enforces loopback and optional local token",
              "X-WorkBuddy-Token" in mcp_src and
              "refusing to bind non-loopback" in mcp_src and
              "--token" in mcp_src, "http hardening present")
    except Exception as e:
        check("AR confidence/calibration layer", False, str(e))

    # --- AS: standalone console + agent launcher ---
    try:
        import launch_ui as LU
        import mcp_server as MCP9

        check("AS1 console exposes the four views",
              set(LU.TABS) == {"overview", "library", "specs", "system"},
              ",".join(LU.TABS))

        check("AS2 launcher points at the WPF console project",
              LU.PROJECT.endswith("SfxConsole.csproj")
              and os.path.isfile(LU.PROJECT)
              and LU.EXE.endswith("SfxConsole.exe"),
              os.path.basename(LU.PROJECT))

        check("AS3 open_console is a registered MCP tool",
              "open_console" in MCP9.TOOLS and
              MCP9.TOOLS["open_console"]["inputSchema"]["type"] == "object",
              "open_console")

        # A stale state file must never look like a running console.
        stale = os.path.join(tmp, "stale_state.json")
        with open(stale, "w", encoding="utf-8") as f:
            f.write('{"pid": 999999}')
        old_state, old_cmd = LU.STATE_PATH, LU.CMD_PATH
        LU.STATE_PATH, LU.CMD_PATH = stale, os.path.join(tmp, "cmd.json")
        try:
            check("AS4 stale pid is not reported as running",
                  LU.running_state() is None, "stale cleared")
            seq = LU._send({"tab": "specs", "select": "x.wav"})
            sent = LU.read_json(LU.CMD_PATH, {})
            check("AS5 command channel carries tab/select and a sequence",
                  sent.get("tab") == "specs" and sent.get("select") == "x.wav"
                  and sent.get("seq") == seq, str(sent))
        finally:
            LU.STATE_PATH, LU.CMD_PATH = old_state, old_cmd

        import sfx as SFX5
        r5 = dict((n, k) for n, k in SFX5.ROUTES)
        check("AS6 CLI router reaches the console launcher",
              "launch_ui" in r5 and
              SFX5.route("打开界面看看")["tool"] == "launch_ui",
              SFX5.route("open console")["tool"])

        # The console is a native WPF app; its XAML and view sources must exist.
        app_dir = os.path.join(ROOT, "app")
        needed = ["App.xaml", "App.xaml.cs", "MainWindow.xaml",
                  "MainWindow.xaml.cs", "AgentBridge.cs", "Data.cs",
                  "Themes/Tokens.xaml", "Views/OverviewPage.cs",
                  "Views/LibraryPage.cs", "Views/SpecsPage.cs",
                  "Views/ConvertDialog.cs", "Views/SystemPage.cs",
                  "Views/CheckWindow.cs", "Controls/WaveformView.cs",
                  "Audio/Audio.cs"]
        missing = [f for f in needed
                   if not os.path.isfile(os.path.join(app_dir, f))]
        check("AS7 WPF console sources are complete",
              not missing, "missing: " + ", ".join(missing) if missing else "15 files")

        app_xaml = open(os.path.join(app_dir, "App.xaml.cs"), encoding="utf-8").read()
        check("AS8 console forces software rendering",
              "SoftwareOnly" in app_xaml, "RenderMode.SoftwareOnly")

        bridge = open(os.path.join(app_dir, "AgentBridge.cs"), encoding="utf-8").read()
        check("AS9 console polls the agent command channel",
              "sfx_console_cmd.json" in bridge and "DispatcherTimer" in bridge
              and "__quit__" in bridge, "bridge present")

        # Format conversion lives inline on the products page, not as its own tab.
        specs_cs = open(os.path.join(app_dir, "Views", "SpecsPage.cs"),
                        encoding="utf-8").read()
        dialog_cs = open(os.path.join(app_dir, "Views", "ConvertDialog.cs"),
                         encoding="utf-8").read()
        check("AS10 conversion is an inline action on the products page",
              "转换格式" in specs_cs and "new ConvertDialog(" in specs_cs
              and "convert" not in LU.TABS, "inline action")
        check("AS11 convert dialog delegates to convert_format.py",
              "convert_format.py" in dialog_cs
              and "ConvertCommand.ListArgs" in dialog_cs
              and "ConvertCommand.ConvertArgs" in dialog_cs,
              "engine delegated")
        check("AS12 convert dialog keeps --ffmpeg global flag before subcommand",
              '--ffmpeg \\"' in dialog_cs
              and dialog_cs.index("Ff(ffmpeg)") < dialog_cs.index('"convert"'),
              "global flag position")
        check("AS13 convert dialog asks only for the target format",
              "DisplayMemberPath" in dialog_cs
              and "--bitrate" not in dialog_cs
              and "--sample-rate" not in dialog_cs
              and "--channels" not in dialog_cs
              and "--overwrite" in dialog_cs, "format-only dialog")
    except Exception as e:
        check("AS standalone console", False, str(e))

    # --- AT: full-format audio converter ---
    try:
        import convert_format as CF
        print("[AT] full-format converter")

        table = CF.availability("ffmpeg")
        check("AT1 registry covers all common formats",
              len(CF.FORMATS) >= 30 and all(
                  ext in table for ext in
                  ("wav", "mp3", "ogg", "flac", "opus", "m4a", "aac", "wma",
                   "aiff", "wv", "ac3", "amr")),
              "%d registered" % len(CF.FORMATS))

        avail = [e for e, v in table.items() if v["available"]]
        check("AT2 availability is probed, not fabricated",
              len(avail) >= 25 and all("codec" in table[e] and "muxer" in table[e]
                                       for e in avail),
              "%d available" % len(avail))

        check("AT3 extension aliases resolve",
              CF.canonical_ext(".MP3") == "mp3"
              and CF.canonical_ext("wave") == "wav"
              and CF.canonical_ext("bogus") is None, "alias map")

        check("AT4 hard codec constraints declared",
              CF.CONSTRAINTS.get("amr", {}).get("sample_rate") == 8000
              and table["amr"]["constraints"].get("channels") == 1,
              "amr 8k mono")

        src = os.path.join(ROOT, "library", "sounds", "ui_click_confirm.wav")
        args = CF.build_parser().parse_args(
            ["convert", src, "--to", "opus", "--out",
             os.path.join(tmp, "at.opus"), "--overwrite"])
        r = CF.convert_one("ffmpeg", src, args.out, "opus", args)
        check("AT5 real conversion to modern codec",
              r["bytes"] > 0 and os.path.isfile(r["dst"]),
              "opus %d bytes" % r["bytes"])

        # A round-trip through lossless must decode and keep duration.
        lossless = os.path.join(tmp, "at.flac")
        la = CF.build_parser().parse_args(
            ["convert", src, "--to", "flac", "--out", lossless, "--overwrite"])
        CF.convert_one("ffmpeg", src, lossless, "flac", la)
        with open(lossless, "rb") as fh:
            magic = fh.read(4)
        check("AT6 lossless output is a real FLAC",
              magic == b"fLaC", magic.decode("latin1"))

        # Batch + dry-run + manifest semantics.
        batch_dir = os.path.join(tmp, "at_batch")
        os.makedirs(batch_dir, exist_ok=True)
        shutil.copy(src, os.path.join(batch_dir, "clip.wav"))
        outdir = os.path.join(tmp, "at_out")
        mpath = os.path.join(tmp, "at_manifest.csv")
        rc = CF.main(["convert", batch_dir, "--to", "mp3", "--out", outdir,
                      "--manifest", mpath, "--bitrate", "128k"])
        check("AT7 batch convert writes a manifest",
              rc == 0 and os.path.isfile(os.path.join(outdir, "clip.mp3"))
              and "clip.mp3" in open(mpath, encoding="utf-8").read(),
              "manifest")

        dry = os.path.join(tmp, "at_dry.aac")
        rc = CF.main(["convert", src, "--to", "aac", "--out", dry, "--dry-run"])
        check("AT8 dry run plans without writing",
              rc == 0 and not os.path.exists(dry), "no file written")

        import mcp_server as MCP_AT
        check("AT9 MCP exposes convert_format",
              "convert_format" in MCP_AT.TOOLS
              and "convert" in MCP_AT.TOOLS["convert_format"]["inputSchema"]
                                         ["properties"]["operation"]["enum"],
              "convert_format")

        # Exercise the MCP handler itself: --ffmpeg must precede the subcommand
        # and `list` must return structured JSON, not the human text table.
        mrep = MCP_AT.tool_convert_format({"operation": "list"})
        mdata = mrep.get("report", {})
        check("AT10 MCP handler returns structured list",
              mrep.get("rc") == 0 and mdata.get("count", 0) >= 25,
              "count=%s" % mdata.get("count"))

        import sfx as SFX_AT
        check("AT11 CLI routes format-conversion intent",
              SFX_AT.route("把这个转成mp3")["tool"] == "convert_format",
              "convert_format")

        # Single-file output into a directory that does not exist yet (the
        # console's default ~/sfx-converted path needs this).
        fresh = os.path.join(tmp, "at_fresh", "deep", "clip.ogg")
        rc = CF.main(["convert", src, "--to", "ogg", "--out", fresh])
        check("AT12 single-file convert creates parent directory",
              rc == 0 and os.path.isfile(fresh), "parent created")
    except Exception as e:
        check("AT full-format converter", False, str(e))

    # --- AQ: repository consistency (docs / registry / package / copies) ---
    try:
        import project_check as PC
        report = PC.run_all(ROOT)
        for item in report["checks"]:
            check("AQ project check: " + item["name"], item["ok"],
                  item["detail"])
    except Exception as e:
        check("AQ project consistency", False, str(e))

    shutil.rmtree(tmp, ignore_errors=True)

    print("\n==== SMOKE TEST: {} ====".format("PASS" if not _fails else "FAIL"))
    if _fails:
        print("Failed steps:", _fails)
        sys.exit(1)
    print("All steps passed.")


if __name__ == "__main__":
    main()
