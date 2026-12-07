#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Expose the whole skill to other agents: MCP stdio + local HTTP JSON-RPC.

No third-party SDK is used — MCP here is JSON-RPC 2.0 over newline-delimited
stdio (`initialize`, `tools/list`, `tools/call`, `ping`). The same dispatcher is
available over a loopback HTTP server for agents that cannot spawn a process.

  python scripts/mcp_server.py                      # MCP over stdio
  python scripts/mcp_server.py --http 127.0.0.1:8765

HTTP endpoints: POST / (JSON-RPC body), GET /health.
The HTTP server binds loopback only and has NO authentication — keep it local.
"""

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import resolve as R  # noqa: E402
import library as L  # noqa: E402
import procedural_bank as PB  # noqa: E402
import inspect_audio as IA  # noqa: E402
import audio_post as AP  # noqa: E402
import convert_format as CF  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"


def _text(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _run_cli(main, args):
    """Call a script's argparse `main`, capturing stdout for JSON-RPC safety."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(args)
    return rc, buf.getvalue()


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def tool_list_sounds(p):
    query = p.get("query") or ""
    limit = int(p.get("limit", 20))
    commercial = bool(p.get("commercial", False))
    lib = L.load_library(p.get("library") or R.DEFAULT_LIBRARY)
    out = []
    if query:
        entry, score, ranked = L.match_library(
            lib, query, commercial=commercial, threshold=0.0)
        for e, s, lic_ok, _ in ranked[:limit]:
            out.append({"source": "library", "id": e.get("id"), "prompt": e.get("prompt"),
                        "license": e.get("license"), "score": round(s, 3),
                        "license_ok": lic_ok, "file": e.get("file")})
    else:
        for e in lib.get("sounds", [])[:limit]:
            out.append({"source": "library", "id": e.get("id"), "prompt": e.get("prompt"),
                        "license": e.get("license"), "file": e.get("file")})
    if p.get("include_bank", True):
        bank = PB.load_bank(p.get("bank") or PB.BANK_PATH)
        entries = bank.get("entries", [])
        if p.get("family"):
            entries = [e for e in entries if e.get("family") == p["family"]]
        if query:
            ranked = PB.best_match(query, commercial=commercial, threshold=0.0,
                                   bank=bank, limit=limit)
            entries = [e for e, _s, _lic in ranked]
        else:
            entries = entries[:limit]
        for e in entries:
            out.append({"source": "bank", "id": e.get("id"), "prompt": e.get("prompt"),
                        "family": e.get("family"), "recipe": e.get("recipe"),
                        "license": e.get("license")})
    return {"count": len(out), "sounds": out}


def tool_resolve_sound(p):
    query = p.get("query")
    if not query:
        raise ValueError("query is required")
    output = p.get("output")
    result = R.resolve(
        query, p.get("library") or R.DEFAULT_LIBRARY,
        commercial=bool(p.get("commercial", False)),
        duration=float(p.get("duration", 5.0)),
        output=output,
        provider=p.get("provider") or "auto",
        no_write_back=bool(p.get("no_write_back", False)),
        semantic=bool(p.get("semantic", False)),
        rebuild_embeddings=False,
        sr=int(p.get("sr", 22050)),
        loudness=float(p.get("loudness", 1.0)),
        use_bank=bool(p.get("use_bank", True)),
        realistic=bool(p.get("realistic", False)),
    )
    result["exists"] = os.path.exists(result.get("path", ""))
    return result


def tool_inspect_audio(p):
    mode = p.get("mode", "describe")
    ffmpeg = p.get("ffmpeg", "ffmpeg")
    if mode == "describe":
        return IA.analyze(p["file"], ffmpeg)
    if mode == "compare":
        a = IA.analyze(p["a"], ffmpeg)
        b = IA.analyze(p["b"], ffmpeg)
        c = IA.compare_features(a, b)
        c["a"] = {"file": a["file"], "descriptors": a["descriptors"]}
        c["b"] = {"file": b["file"], "descriptors": b["descriptors"]}
        return c
    if mode == "rank":
        ref = IA.analyze(p["reference"], ffmpeg)
        ranked = []
        for f in p.get("candidates", []):
            feat = IA.analyze(f, ffmpeg)
            c = IA.compare_features(feat, ref)
            q = IA.quality_score(feat)
            ranked.append({"file": f, "similarity": c["similarity"],
                           "quality": q,
                           "score": round(0.7 * c["similarity"] + 0.3 * q["score"] / 10, 4),
                           "notes": c["notes"], "flags": feat["flags"]})
        ranked.sort(key=lambda x: x["score"], reverse=True)
        return {"ranked": ranked[:int(p.get("limit", 10))]}
    if mode == "pick":
        ranked = []
        for f in p.get("candidates", []):
            feat = IA.analyze(f, ffmpeg)
            ranked.append({"file": f, "quality": IA.quality_score(feat),
                           "flags": feat["flags"], "descriptors": feat["descriptors"]})
        ranked.sort(key=lambda x: x["quality"]["score"], reverse=True)
        return {"best": ranked[0] if ranked else None, "ranked": ranked}
    raise ValueError("unknown inspect mode: %s" % mode)


def tool_check_audio(p):
    args = ["check", p["file"], "--ffmpeg", p.get("ffmpeg", "ffmpeg")]
    if "lufs" in p:
        args += ["--lufs", str(p["lufs"])]
    if "tol" in p:
        args += ["--tol", str(p["tol"])]
    if "max_tp" in p:
        args += ["--max-tp", str(p["max_tp"])]
    if "min_ms" in p:
        args += ["--min-ms", str(p["min_ms"])]
    rc, output = _run_cli(IA.main, args)
    return {"rc": rc, "report": json.loads(output)}


def _write_design(design):
    if isinstance(design, str):
        return design  # already a path
    fd, path = tempfile.mkstemp(prefix="mcp_seds_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(design, f, ensure_ascii=False)
    return path


def tool_synthesize_seds(p):
    import synth_seds as SS
    design = p.get("design") or p.get("path")
    if not design:
        raise ValueError("design or path is required")
    path = _write_design(design)
    out = p.get("out") or os.path.join(tempfile.gettempdir(), "mcp_seds_out")
    args = [path, "--out", out]
    if p.get("verify"):
        args.append("--verify")
    if p.get("manifest"):
        args.append("--manifest")
    if p.get("incremental"):
        args.append("--incremental")
    if p.get("force"):
        args.append("--force")
    if not p.get("ogg", True):
        args.append("--no-ogg")
    rc, log = _run_cli(SS.main, args)
    res = {"rc": rc, "out": os.path.abspath(out), "log": log}
    vp = os.path.join(out, "verification.csv")
    if os.path.exists(vp):
        import csv
        with open(vp, encoding="utf-8") as f:
            res["verification"] = list(csv.DictReader(f))
    return res


def tool_validate_seds(p):
    import validate_seds as V
    design = p.get("design") or p.get("path")
    if not design:
        raise ValueError("design or path is required")
    path = _write_design(design)
    rc, output = _run_cli(V.main, [path, "--json"])
    return {"rc": rc, "report": json.loads(output)}


def tool_postprocess(p):
    op = p.get("operation") or p.get("cmd")
    src = p.get("src") or p.get("file")
    if op == "tag":
        args = ["tag", src]
        if p.get("out"):
            args += ["--out", p["out"]]
        for key in ("license", "source", "id", "title", "artist", "comment"):
            if p.get(key) is not None:
                args += ["--" + key, str(p[key])]
    elif op == "normalize":
        args = ["normalize", src, "--lufs", str(p.get("lufs", -16.0)),
                "--tp", str(p.get("tp", -1.5))]
        if p.get("out"):
            args += ["--out", p["out"]]
    elif op == "convert":
        args = ["convert", src, "--to", p.get("to", "ogg")]
        if p.get("out"):
            args += ["--out", p["out"]]
        if p.get("normalize"):
            args.append("--normalize")
        args += ["--lufs", str(p.get("lufs", -16.0))]
    else:
        raise ValueError("operation must be normalize, convert or tag")
    args[1:1] = ["--ffmpeg", p.get("ffmpeg", "ffmpeg")]
    rc, output = _run_cli(AP.main, args)
    return {"rc": rc, "report": json.loads(output)}


def tool_convert_format(p):
    """List formats, probe a source, or convert between all common audio formats."""
    op = p.get("operation") or "convert"
    if op == "list":
        # MCP always returns structured data; the CLI's plain-text table is for
        # humans and cannot be embedded in a JSON-RPC content part.
        args = ["list", "--json"]
        if p.get("format"):
            args += ["--format", str(p["format"])]
    elif op == "probe":
        src = p.get("src") or p.get("file")
        if not src:
            raise ValueError("src is required for probe")
        args = ["probe", src]
    elif op == "convert":
        src = p.get("src") or p.get("file")
        if not src:
            raise ValueError("src is required for convert")
        to = p.get("to")
        if not to:
            raise ValueError("to is required for convert")
        args = ["convert", src, "--to", str(to)]
        for key, flag in (("out", "--out"), ("bitrate", "--bitrate"),
                          ("manifest", "--manifest")):
            if p.get(key) is not None:
                args += [flag, str(p[key])]
        for key, flag in (("quality", "--quality"),
                          ("sample_rate", "--sample-rate"),
                          ("channels", "--channels")):
            if p.get(key) is not None:
                args += [flag, str(p[key])]
        for key in ("overwrite", "dry_run"):
            if p.get(key):
                args.append("--" + key.replace("_", "-"))
    else:
        raise ValueError("operation must be list, probe or convert")
    # --ffmpeg is a GLOBAL option and must precede the subcommand.
    args[0:0] = ["--ffmpeg", p.get("ffmpeg", "ffmpeg")]
    rc, output = _run_cli(CF.main, args)
    return {"rc": rc, "report": json.loads(output)}


def tool_compose_audio(p):
    import compose as C
    design = p.get("design") or p.get("path")
    if not design:
        raise ValueError("design or path is required")
    path = _write_design(design)
    out = p.get("out") or os.path.join(tempfile.gettempdir(), "mcp_compose.wav")
    args = [path, "--out", out]
    if p.get("lufs") is not None:
        args += ["--lufs", str(p["lufs"])]
    rc, output = _run_cli(C.main, args)
    try:
        report = json.loads(output)
    except ValueError:
        report = {"log": output}
    return {"rc": rc, "out": os.path.abspath(out), "report": report}


def tool_batch_resolve(p):
    import batch_resolve as B
    queries = p.get("queries")
    if not queries:
        if p.get("query"):
            queries = [p["query"]]
        else:
            raise ValueError("query or queries is required")
    out_dir = p.get("out_dir") or os.path.join(tempfile.gettempdir(), "mcp_sfx_pack")
    report = B.batch(
        B.read_queries(queries, p.get("presets") or []),
        out_dir,
        p.get("library") or R.DEFAULT_LIBRARY,
        bool(p.get("commercial", False)),
        float(p.get("duration", 5.0)),
        p.get("provider") or "auto",
        bool(p.get("use_bank", True)),
        bool(p.get("realistic", False)),
        bool(p.get("write_back", True)),
        bool(p.get("tag", False)),
        p.get("ffmpeg", "ffmpeg"),
    )
    return {"total": report["total"], "ok": report["ok"],
            "failed": report["failed"], "out_dir": report["out_dir"],
            "manifest": report["manifest"], "failures": report["failures"]}


def tool_license_audit(p):
    import license_audit as LA
    args = []
    if p.get("library"):
        args += ["--library", p["library"]]
    if p.get("dir"):
        args += ["--dir", p["dir"]]
    if p.get("delivery_only"):
        args.append("--delivery-only")
    if p.get("strict"):
        args.append("--strict")
    rc, output = _run_cli(LA.main, args)
    return {"rc": rc, "report": json.loads(output)}


def tool_library_stats(p):
    lib = L.load_library(p.get("library") or R.DEFAULT_LIBRARY)
    sounds = lib.get("sounds", [])
    bank = PB.load_bank(p.get("bank") or PB.BANK_PATH)
    from collections import Counter
    from generate import available_realistic_provider
    chosen, env = available_realistic_provider()
    return {
        "curated_count": len(sounds),
        "licenses": dict(Counter(s.get("license") for s in sounds)),
        "bank_count": len(bank.get("entries", [])),
        "bank_families": dict(Counter(e.get("family") for e in bank.get("entries", []))),
        "semantic_meta": lib.get("embedding_meta"),
        "realistic_connector": chosen,
        "realistic_configured_by": env,
    }


def tool_alter_audio(p):
    import alter_audio as A
    offsets = p.get("offsets") or []
    if p.get("phrases"):
        offsets = offsets + A.parse_offsets(p["phrases"])
    if p.get("preset"):
        offsets = offsets + A.parse_offsets([p["preset"]])
    if not offsets:
        raise ValueError("offsets / phrases / preset is required "
                         "(e.g. ['brighter','longer'] or 更亮 更长)")
    return A.alter(p["src"], p["out"], list(dict.fromkeys(offsets)),
                   p.get("amount", 1.0), p.get("ffmpeg", "ffmpeg"),
                   lufs=p.get("lufs"))


def tool_semantic_info(p):
    import semantic_engine as SE
    return SE.info()


def tool_variations(p):
    import variation as V
    out = p.get("out") or tempfile.mkdtemp(prefix="sfx_variations_")
    return V.make_variations(
        p["src"], out, count=int(p.get("count", 6)), seed=int(p.get("seed", 42)),
        lufs=p.get("lufs", -18.0), tp=p.get("tp", -1.5),
        preset=p.get("preset", "game"), ffmpeg=p.get("ffmpeg", "ffmpeg"),
        normalize=bool(p.get("normalize", True)),
        include_original=bool(p.get("include_original", False)))


def tool_loopify(p):
    import loopify as LP
    return LP.make_loop(
        p["src"], p["out"], crossfade_ms=float(p.get("crossfade_ms", 250)),
        start_ms=p.get("start_ms"), end_ms=p.get("end_ms"),
        ffmpeg=p.get("ffmpeg", "ffmpeg"), lufs=p.get("lufs"),
        tp=p.get("tp", -1.5), search_fraction=float(p.get("search_fraction", 0.5)))


def tool_dedupe(p):
    import dedupe as D
    mode = p.get("mode", "compare")
    ffmpeg = p.get("ffmpeg", "ffmpeg")
    if mode == "compare":
        a = D.fingerprint(p["a"], ffmpeg)
        b = D.fingerprint(p["b"], ffmpeg)
        r = D.similarity(a, b)
        r.update({"a": p["a"], "b": p["b"]})
        return r
    if mode == "hash":
        fp = D.fingerprint(p["file"], ffmpeg)
        return {"file": p["file"], "frames": fp["frames"],
                "hash_count": len(fp["hashes"]), "duration_ms": fp["duration_ms"]}
    files = p.get("files") or []
    fps = {}
    for f in files:
        fps[os.path.abspath(f)] = D.fingerprint(f, ffmpeg)
    keys = sorted(fps)
    pairs = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            r = D.similarity(fps[a], fps[b])
            if r["verdict"] != "DIFFERENT":
                pairs.append({"a": a, "b": b, **r})
    return {"scanned": len(files), "pairs": pairs}


def tool_auto_tag(p):
    import auto_tag as AT
    info = AT.infer(p["file"], p.get("ffmpeg", "ffmpeg"))
    if p.get("apply"):
        if not p.get("license") or p["license"] == "unknown":
            raise ValueError("license is required to register an auto-tagged clip")
        info["registration"] = AT._register(
            p.get("library") or R.DEFAULT_LIBRARY, p["file"],
            p.get("id") or R.slugify(os.path.splitext(os.path.basename(p["file"]))[0]),
            info, p["license"], p.get("source") or "auto_tag",
            p.get("ffmpeg", "ffmpeg"), bool(p.get("dedupe", True)))
    return info


def tool_feedback(p):
    import feedback as FB
    path = FB.path_for(p.get("library") or R.DEFAULT_LIBRARY)
    op = p.get("op", "stats")
    if op in ("accept", "reject"):
        return FB.record(path, p["query"], p["id"], op, float(p.get("weight", 1.0)))
    if op == "stats":
        return FB.stats(path)
    if op == "reset":
        if not p.get("confirm"):
            raise ValueError("reset requires confirm=true")
        if os.path.exists(path):
            os.remove(path)
        return {"reset": True, "file": path}
    raise ValueError("unknown feedback op: %s" % op)


def tool_export_profiles(p):
    import export_profiles as EP
    args = argparse.Namespace(
        dir=p.get("dirs") or [], manifest=p.get("manifest"),
        library=p.get("library"))
    items = EP.collect(args)
    if not items:
        raise ValueError("no audio inputs found")
    profiles = sorted(EP.PROFILES) if p.get("profile", "all") == "all" else \
        [x for x in str(p["profile"]).split(",") if x]
    bad = [x for x in profiles if x not in EP.PROFILES]
    if bad:
        raise ValueError("unknown profiles: %s" % bad)
    r = EP.export_pack(items, p["out"], profiles, p.get("ffmpeg", "ffmpeg"),
                       p.get("lufs"), p.get("tp", -1.5))
    return {k: v for k, v in r.items() if k != "rows"}


def tool_pack_qa(p):
    import pack_qa as QA
    d = {"dir": p.get("dirs") or [], "manifest": p.get("manifest")}
    files = QA.collect(d["dir"], d["manifest"])
    if not files:
        raise ValueError("no audio files found")
    target = p.get("target_lufs")
    if p.get("fix"):
        probe = QA.audit(files, p.get("ffmpeg", "ffmpeg"), target,
                         float(p.get("tol", 3.0)))
        sr = p.get("target_sr") or probe.get("dominant_sample_rate")
        r = QA.fix_pack(files, p["fix_dir"], target, p.get("ffmpeg", "ffmpeg"),
                        p.get("tp", -1.5), float(p.get("tol", 3.0)), sr)
    else:
        r = QA.audit(files, p.get("ffmpeg", "ffmpeg"), target,
                     float(p.get("tol", 3.0)))
    r["blocking"] = not r.get("ok", False)
    return {k: v for k, v in r.items() if k not in ("rows", "issues")}


def tool_benchmark(p):
    import benchmark as BM
    return BM.run(p.get("library"), p.get("bank"))


def tool_nl_to_seds(p):
    import nl_to_seds as NL
    docs = p.get("texts") or []
    if p.get("text"):
        docs.append(p["text"])
    if not docs:
        raise ValueError("texts or text is required")
    doc = NL.build_document(docs, module_name=p.get("module"),
                            platform=p.get("platform", "mobile"))
    if p.get("out"):
        with open(p["out"], "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        return {"written": p["out"], "entries": len(doc["sfx"])}
    return doc


def tool_html_preview(p):
    import html_preview as HP
    dirs = p.get("dirs") or []
    if not dirs:
        raise ValueError("dirs is required")
    out = p["out"]
    items = HP.collect(dirs, p.get("ffmpeg", "ffmpeg"))
    return {"html": HP.build_html(items, p.get("title") or "Sound Pack Audition", out),
            "clips": len(items)}


def tool_sfx_family(p):
    import sfx_family as SF
    if not p.get("design") and not (p.get("recipe") and p.get("axes")):
        raise ValueError("design JSON or recipe+axes required")
    if p.get("design"):
        if isinstance(p["design"], str):
            with open(p["design"], encoding="utf-8") as f:
                design = json.load(f)
        else:
            design = p["design"]
    else:
        base = dict(p.get("base") or {})
        base["recipe"] = p["recipe"]  # to_bank_entries reads base.recipe
        design = {"family": p.get("family", "family"), "base": base,
                  "axes": p["axes"]}
    entries = SF.to_bank_entries(design, design.get("family", "family"),
                                 p.get("base_id", "sfx"))
    out = {"family": design.get("family", "family"),
           "recipe": design.get("base", {}).get("recipe"),
           "members": len(entries),
           "axis_effectiveness":
               {k: bool(v) for k, v in
                SF.axis_effectiveness(design, design.get("base", {}).get("recipe")).items()},
           "entries": [{"id": e["id"], "axis": e.get("axis_values", {}),
                        "params": e["params"]} for e in entries]}
    if p.get("render"):
        render_dir = p.get("render_dir") or "family_out"
        rows = SF.render_family(entries, render_dir, p.get("ffmpeg", "ffmpeg"))
        out["render_dir"] = os.path.abspath(render_dir)
        out["manifest"] = SF.manifest(design, rows, render_dir)
        out["metrics"] = [{"id": r["id"], "lufs": r["lufs"],
                           "tp": r["true_peak_dbtp"], "flags": r["flags"]} for r in rows]
    return out


def tool_transmit(p):
    import transmit as TX
    if not p.get("src") or not p.get("out"):
        raise ValueError("src and out are required")
    r = TX.transmit(p["src"], p["out"], p.get("preset", "phone"),
                    p.get("amount", 1.0), p.get("lufs"),
                    p.get("tp", -1.5), p.get("ffmpeg", "ffmpeg"))
    return {"preset": r["preset"], "output": r["output"],
            "before": r["before"], "after": r["after"],
            "bandwidth_note": r["bandwidth_note"]}


def tool_cluster_sounds(p):
    import cluster_sounds as CS
    dirs = p.get("dirs") or []
    if not dirs:
        raise ValueError("dirs is required")
    return CS.report(dirs, p.get("min_similarity", 0.85),
                     p.get("ffmpeg", "ffmpeg"))


def tool_spectrogram(p):
    import spectrogram as SP
    if not p.get("src") or not p.get("out"):
        raise ValueError("src and out are required")
    r = SP.export(p["src"], p["out"], p.get("type", "spectrogram"),
                  p.get("width", 1200), p.get("height", 300),
                  p.get("palette", "magma"), p.get("legend", True),
                  p.get("title"), p.get("ffmpeg", "ffmpeg"))
    return r


def tool_layer_stack(p):
    import layer_stack as LS
    design = p.get("design")
    if not design and p.get("path"):
        with open(p["path"], encoding="utf-8") as f:
            design = json.load(f)
    if not design:
        raise ValueError("design or path is required")
    return LS.render_stack(design, p["out"], p.get("library"),
                           p.get("ffmpeg", "ffmpeg"))


def tool_spatialize(p):
    import spatialize as SP
    sig, sr = SP.decode(p.get("ffmpeg", "ffmpeg"), p["src"])
    if p.get("mode") == "sweep":
        out_dir = p["out_dir"]
        os.makedirs(out_dir, exist_ok=True)
        rows = []
        steps = max(2, int(p.get("steps", 7)))
        for i in range(steps):
            az = -90.0 + 180.0 * i / (steps - 1)
            left, right, rep = SP.render(
                sig, sr, az, p.get("elevation", 0), p.get("distance", 1),
                p.get("room", "none"), not p.get("head_shadow", True),
                int(p.get("seed", 0)))
            rep["output"] = SP.write_stereo(
                os.path.join(out_dir, "az_%+04d.wav" % int(az)), left, right, sr)
            rows.append(rep)
        return {"count": len(rows), "out_dir": os.path.abspath(out_dir),
                "positions": rows}
    left, right, rep = SP.render(
        sig, sr, p.get("azimuth", -45.0), p.get("elevation", 0.0),
        p.get("distance", 1.0), p.get("room", "none"),
        not p.get("head_shadow", True), int(p.get("seed", 0)))
    if p.get("out"):
        rep["output"] = SP.write_stereo(p["out"], left, right, sr)
    return rep


def tool_reverb(p):
    import reverb_room as RV
    room = p.get("room", "small")
    dims = tuple(float(v) for v in p["dims"].split(",")) if p.get("dims") else None
    if dims and len(dims) != 3:
        raise ValueError("dims must be L,W,H")
    preset_dims, preset_rt = (None, None) if dims else RV._resolve_preset(room)
    dims = dims or preset_dims
    rt60 = float(p.get("rt60") or preset_rt or 0.5)
    h, rep = RV.rir(dims, rt60, int(p.get("sr", 48000)),
                    max_order=int(p.get("max_order", 5)),
                    diffusion=float(p.get("diffusion", 0.45)),
                    seed=int(p.get("seed", 0)))
    op = p.get("operation", "apply")
    if op == "rir":
        if not p.get("out"):
            raise ValueError("out is required for rir")
        rep["output"] = RV.write_wav(p["out"], h, int(p.get("sr", 48000)))
        return rep
    x = RV.decode(p.get("ffmpeg", "ffmpeg"), p["src"], int(p.get("sr", 48000)))
    if op == "audit":
        total = float(h.sum())
        rep["tail_energy_ratio"] = round(
            float(h[int(p.get("sr", 48000) * 0.08):].sum() / max(total, 1e-9)), 4)
        return rep
    y = RV.apply_reverb(x, int(p.get("sr", 48000)), h,
                        float(p.get("dry", 1.0)), float(p.get("wet", 0.25)))
    rep["output"] = RV.write_wav(p["out"], y, int(p.get("sr", 48000)))
    return rep


def tool_onsets(p):
    import onset_detect as OD
    sig, sr = OD.IA.decode(p.get("ffmpeg", "ffmpeg"), p["src"])
    onsets, meta = OD.detect(sig, sr, float(p.get("sensitivity", 1.0)),
                             float(p.get("min_gap_ms", 80)))
    result = {"file": os.path.abspath(p["src"]), "count": len(onsets),
              "onsets": onsets, "meta": meta}
    if p.get("srt"):
        result["srt"] = OD.write_srt(p["srt"], onsets)
    if p.get("csv"):
        import csv
        os.makedirs(os.path.dirname(os.path.abspath(p["csv"])) or ".", exist_ok=True)
        with open(p["csv"], "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["ms", "strength"])
            w.writeheader()
            w.writerows(onsets)
        result["csv"] = os.path.abspath(p["csv"])
    if p.get("cues"):
        result["cues"] = OD.write_cues(
            p["cues"], onsets, p.get("cue_source", "bank"),
            p.get("cue_query", "footstep"))
    return result


def tool_bwf_meta(p):
    import bwf_meta as BW
    op = p.get("operation", "show")
    if op == "audit":
        return BW.audit(p["path"], bool(p.get("strict", False)))
    if op == "show":
        return BW.read(p["path"])
    return BW.write(p["path"], p.get("out"), p.get("description"),
                    p.get("originator"), p.get("reference"),
                    p.get("license"), p.get("source"), p.get("id"),
                    p.get("date"), p.get("time"), int(p.get("timeref", 0)))


def tool_doctor(p):
    import doctor as D
    return D.run()


def tool_granular(p):
    import granular as GR
    sig, sr = GR.IA.decode(p.get("ffmpeg", "ffmpeg"), p["src"])
    op = p.get("operation", "stretch")
    if op == "stretch":
        y, rep = GR.grains(sig, sr, p.get("grain_ms", 80), p.get("hop_ms", 30),
                           factor=float(p.get("factor", 1.5)),
                           jitter_ms=float(p.get("jitter_ms", 0)),
                           seed=int(p.get("seed", 0)))
    elif op == "pitch":
        y, rep = GR.grains(sig, sr, p.get("grain_ms", 80), p.get("hop_ms", 30),
                           semitones=float(p.get("semitones", 0)),
                           jitter_ms=float(p.get("jitter_ms", 0)),
                           seed=int(p.get("seed", 0)))
    else:
        y, rep = GR.grains(sig, sr, p.get("grain_ms", 80), p.get("hop_ms", 30),
                           spread=float(p.get("spread", 7)),
                           duration_s=float(p.get("duration", 8)),
                           jitter_ms=float(p.get("jitter_ms", 0)),
                           seed=int(p.get("seed", 0)))
    rep["output"] = GR.write_wav(p["out"], y, sr)
    return rep


def tool_audio_search(p):
    import audio_search as AS
    ns = argparse.Namespace(dir=p.get("dirs") or [], library=p.get("library"),
                            bank=bool(p.get("bank")))
    targets = AS.collect_targets(ns)
    if not targets:
        raise ValueError("dirs, library or bank is required")
    return AS.search(p.get("ffmpeg", "ffmpeg"), p["reference"], targets,
                     int(p.get("limit", 10)), not p.get("no_explain", False))


def tool_soundscape(p):
    import soundscape as SC
    design = SC.build_design(p["scene"], float(p.get("duration", 8.0)),
                             float(p.get("lufs", -18.0)),
                             float(p.get("tp", -1.5)))
    if p.get("dry_run"):
        return design
    return SC.render(design, p["out"], p.get("ffmpeg", "ffmpeg"),
                     p.get("library"), not p.get("no_stems", False))


def tool_platform_targets(p):
    import platform_targets as PT
    op = p.get("operation", "list")
    if op == "list":
        return PT.TARGETS
    if op == "plan":
        return PT.plan(p.get("target", "game"))
    if op == "normalize":
        return PT.normalize(p.get("ffmpeg", "ffmpeg"), p["src"], p["out"],
                            p.get("target", "game"))
    return PT.audit(p.get("ffmpeg", "ffmpeg"), p.get("dirs") or [],
                    p.get("target", "game"), bool(p.get("strict", False)))


def tool_video_align(p):
    import video_align as VA
    events, meta = VA.detect_events(p.get("ffmpeg", "ffmpeg"), p["video"],
                                    float(p.get("fps", 4.0)),
                                    float(p.get("sensitivity", 1.0)),
                                    float(p.get("min_gap_ms", 250.0)))
    result = {"count": len(events), "events": events, "meta": meta}
    if p.get("cues"):
        result["cues"] = OD_write_cues(p["cues"], events, p.get("cue_query", "footstep"))
    if p.get("srt"):
        import onset_detect as OD
        result["srt"] = OD.write_srt(p["srt"], events, "foley")
    return result


def OD_write_cues(path, events, query):
    import onset_detect as OD
    return OD.write_cues(path, events, "bank", query)


def tool_audio_repair(p):
    import audio_repair as AR
    x, sr = AR.decode(p.get("ffmpeg", "ffmpeg"), p["src"], int(p.get("sr", 48000)))
    ns = None
    if p.get("noise_start_ms") is not None and p.get("noise_end_ms") is not None:
        ns = (int(p["noise_start_ms"] / 1000 * sr), int(p["noise_end_ms"] / 1000 * sr))
    y, rep = AR.repair(x, sr, bool(p.get("dc", False)),
                       bool(p.get("declip", False)),
                       bool(p.get("denoise", False)), ns,
                       float(p.get("alpha", 1.6)))
    rep["output"] = AR.write_wav(p["out"], y, sr)
    return rep


def tool_ducking(p):
    import ducking as DK
    fg = DK.decode(p.get("ffmpeg", "ffmpeg"), p["foreground"],
                   int(p.get("sr", 48000)))
    bg = DK.decode(p.get("ffmpeg", "ffmpeg"), p["background"],
                   int(p.get("sr", 48000)))
    bed, mixed, rep = DK.duck(fg, bg, int(p.get("sr", 48000)),
                              float(p.get("depth", 0.65)),
                              float(p.get("threshold_db", -34.0)))
    os.makedirs(p["out_dir"], exist_ok=True)
    rep["ducked_bed"] = DK.write_wav(os.path.join(p["out_dir"], "ducked_bed.wav"),
                                     bed, int(p.get("sr", 48000)))
    rep["mix"] = DK.write_wav(os.path.join(p["out_dir"], "ducked_mix.wav"),
                              mixed, int(p.get("sr", 48000)))
    return rep


def tool_ambisonic(p):
    import ambisonic as AB
    sr = int(p.get("sr", 48000))
    if p.get("sources"):
        with open(p["sources"], encoding="utf-8") as f:
            spec = json.load(f)
        sources = [{**item, "samples": AB.decode(p.get("ffmpeg", "ffmpeg"),
                                                  item["file"], sr)}
                   for item in spec]
    else:
        sources = [{"file": p["src"],
                    "samples": AB.decode(p.get("ffmpeg", "ffmpeg"), p["src"], sr),
                    "azimuth": p.get("azimuth", 0.0),
                    "elevation": p.get("elevation", 0.0),
                    "distance": p.get("distance", 1.0)}]
    matrix, rep = AB.render(sources, sr, p.get("format", "foa"))
    rep["output"] = AB.write_multichannel(p["out"], matrix, sr)
    return rep


def tool_bandwidth_extend(p):
    import bandwidth_extend as BX
    x = BX.decode(p.get("ffmpeg", "ffmpeg"), p["src"], int(p.get("sr", 22050)))
    if p.get("mode", "spectral") == "harmonic":
        y, _ = BX.harmonic_extend(x, float(p.get("amount", 0.4)),
                                  float(p.get("drive", 3.0)))
        out_sr = int(p.get("sr", 22050))
    else:
        y, out_sr = BX.spectral_extend(x, int(p.get("sr", 22050)),
                                      float(p.get("amount", 0.4)),
                                      int(p.get("seed", 0)))
    return {"mode": p.get("mode", "spectral"), "output_sr": out_sr,
            "output": BX.write_wav(p["out"], y, out_sr)}


def tool_blind_test(p):
    import blind_test as BT
    return BT.build(p["a_dir"], p["b_dir"], p["out"], int(p.get("seed", 0)),
                    p.get("question", "Which sounds better?"))


def tool_i18n_intents(p):
    import i18n_intents as IX
    texts = list(p.get("texts") or [])
    if p.get("batch"):
        with open(p["batch"], encoding="utf-8") as f:
            texts += [l.strip() for l in f if l.strip() and not l.startswith("#")]
    return {"count": len(texts), "results": [IX.map_query(t) for t in texts]}


def tool_parallel_batch(p):
    import parallel_batch as PBatch
    import resolve as R
    queries = PBatch.read_queries(p.get("queries") or [])
    rep = PBatch.batch(queries, p["out_dir"], p.get("library") or R.DEFAULT_LIBRARY,
                       int(p.get("workers", 4)), bool(p.get("commercial", False)),
                       float(p.get("duration", 5.0)), not p.get("no_bank", False),
                       p.get("provider", "auto"), bool(p.get("realistic", False)))
    return {k: rep[k] for k in ("queries", "workers", "ok", "failed",
                                "out_dir", "manifest")}


def tool_voice_to_sfx(p):
    import voice_to_sfx as VS
    texts = list(p.get("texts") or [])
    if p.get("batch"):
        with open(p["batch"], encoding="utf-8") as f:
            texts += [l.strip() for l in f if l.strip() and not l.startswith("#")]
    if len(texts) == 1 and p.get("out"):
        return VS.generate_one(texts[0], p["out"], float(p.get("duration", 5.0)),
                               bool(p.get("commercial", False)), p.get("style"),
                               bool(p.get("realistic", False)),
                               p.get("provider", "auto"))
    if not p.get("out_dir"):
        raise ValueError("out or out_dir is required")
    os.makedirs(p["out_dir"], exist_ok=True)
    rows = [VS.generate_one(t, os.path.join(p["out_dir"], "voice_%03d.wav" % i),
                            float(p.get("duration", 5.0)),
                            bool(p.get("commercial", False)), p.get("style"),
                            bool(p.get("realistic", False)),
                            p.get("provider", "auto"))
            for i, t in enumerate(texts)]
    return {"count": len(rows), "ok": sum(1 for r in rows if r.get("ok")), "rows": rows}


def tool_game_events(p):
    import game_events as GE
    doc = p.get("design")
    if isinstance(doc, str):
        with open(doc, encoding="utf-8") as f:
            doc = json.load(f)
    if p.get("example"):
        return GE._example()
    if not doc:
        raise ValueError("design or example is required")
    if p.get("validate_only"):
        return GE.validate(doc)
    return GE.build(doc, p["out"])


def tool_sfx_cli(p):
    import sfx as CLI
    op = p.get("op", "list")
    if op == "list":
        return {"count": len(CLI.tools()), "tools": CLI.tools()}
    if op == "route":
        return CLI.route(p.get("text", ""))
    raise ValueError("op must be list or route")


def tool_project_workspace(p):
    import project_workspace as PW
    op = p.get("op", "status")
    root = p.get("root")
    if not root:
        raise ValueError("root is required")
    if op == "init":
        return PW.init(root, p.get("name"))
    if op == "add":
        return PW.add(root, p)
    if op == "status":
        return PW.status(root)
    if op == "verify":
        return PW.verify(root)
    if op == "snapshot":
        return PW.snapshot(root, p.get("label", ""))
    if op == "diff":
        return PW.diff(root, p.get("snapshot"))
    if op == "rollback":
        return PW.rollback(root, p["snapshot"], bool(p.get("apply", False)))
    if op == "undo":
        return PW.undo(root, bool(p.get("apply", False)))
    raise ValueError("unknown workspace op: " + op)


def tool_package_sign(p):
    import package_sign as PS
    if p.get("op", "verify") == "sign":
        return PS.sign(p["root"], p.get("out"), bool(p.get("embed", False)), p.get("note", ""))
    return PS.verify(p["root"], p.get("manifest"))


def tool_diagnose(p):
    import diagnose as D
    return D.diagnose(p["src"], float(p.get("target_lufs", -16.0)),
                      p.get("ffmpeg", "ffmpeg"))


def tool_reaper_export(p):
    import reaper_export as RE
    doc = p.get("design")
    if isinstance(doc, str):
        with open(doc, encoding="utf-8") as f:
            doc = json.load(f)
    return RE.build(doc or {}, p["out"], bool(p.get("copy_audio", False)),
                    p.get("ffmpeg", "ffmpeg"))


def tool_timeline_editor(p):
    import timeline_editor as TE
    return TE.build(p["source"], p["out"], p.get("ffmpeg", "ffmpeg"))


def tool_reference_match(p):
    import reference_match as RM
    return RM.match(p["reference"], p["target"], p["out"], p.get("ffmpeg", "ffmpeg"),
                    float(p.get("max_db", 6.0)), bool(p.get("loudness", True)))


def tool_import_library(p):
    import import_library as IL
    return IL.apply_import(p["source"], p.get("index"),
                           p.get("license", "unknown"), p.get("source_name"),
                           bool(p.get("copy", False)), not bool(p.get("apply", False)))


def tool_provider_bridge(p):
    import provider_bridge as PBG
    op = p.get("op", "list")
    if op == "list":
        return PBG.catalog(bool(p.get("commercial", False)))
    if op == "check":
        return PBG.check()
    if op == "generate":
        return PBG.generate(p["text"], p["out"], bool(p.get("realistic", False)),
                            p.get("provider", "auto"), float(p.get("duration", 5.0)),
                            bool(p.get("commercial", False)), p.get("style"))
    raise ValueError("unknown provider op: " + op)


def tool_benchmark_corpus(p):
    import benchmark_corpus as BC
    op = p.get("op", "status")
    root = p.get("root")
    if not root:
        raise ValueError("root is required")
    if op == "init":
        return BC.init(root)
    if op == "add-source":
        return BC.add_source(root, p["url"], p["license"], p["sha256"], p.get("label", ""))
    if op == "download":
        return BC.download(root)
    if op == "add-local":
        return BC.add_local(root, p["audio"], p["query"], p["expected_id"],
                            p.get("license", "cc0"))
    if op == "build":
        return BC.build(root, p["out"])
    if op == "run":
        return BC.run(root, p.get("library"), p.get("bank"))
    d = BC._load(root)
    return {"ok": True, "sources": len(d["sources"]), "entries": len(d["entries"])}


def tool_foley_materials(p):
    import foley_materials as FM
    op = p.get("op", "list")
    if op == "render":
        return FM.render(p["out"], p.get("surface", "concrete"), p.get("action", "footstep"),
                         float(p.get("force", 0.7)), p.get("shoe", "sneaker"),
                         int(p.get("seed", 1)), p.get("duration_ms"))
    if op == "sweep":
        return FM.sweep(p["out_dir"], p["axis"], list(p["values"]),
                        p.get("surface", "concrete"), p.get("action", "footstep"),
                        p.get("shoe", "sneaker"), int(p.get("seed", 1)))
    return {"ok": True, "surfaces": sorted(FM.SURFACES), "shoes": sorted(FM.SHOES),
            "actions": list(FM.ACTIONS)}


def tool_motion_path(p):
    import motion_path as MP
    import reverb_room as RVX
    import spatialize as SPX
    src, out = p["src"], p["out"]
    keys = p.get("keys")
    if isinstance(keys, str):
        keys = json.load(open(keys, encoding="utf-8"))
    ffmpeg = p.get("ffmpeg", "ffmpeg")
    sig, sr = SPX.decode(ffmpeg, src, 48000)
    t, az, el, dist = MP.keyframes(p.get("path", "flyby"),
                                   float(p.get("duration", 3.0)),
                                   int(p.get("fps", 120)), keys,
                                   float(p.get("az_from", -90)),
                                   float(p.get("az_to", 90)),
                                   float(p.get("dist_from", 6)),
                                   float(p.get("dist_to", 6)),
                                   float(p.get("closest", 1.5)),
                                   float(p.get("elevation", 0)))
    left, right, rep = MP.render(sig, sr, t, az, el, dist,
                                 p.get("room", "none"),
                                 float(p.get("doppler", 1.0)),
                                 int(p.get("seed", 0)), int(p.get("fps", 120)))
    rep["output"] = SPX.write_stereo(out, left, right, sr)
    rep["ok"] = True
    return rep


def tool_occlusion(p):
    import occlusion as OC
    import reverb_room as RVX
    ffmpeg = p.get("ffmpeg", "ffmpeg")
    sig = RVX.decode(ffmpeg, p["src"], 48000)
    sr = 48000
    amt = OC.amount_curve(len(sig), sr, p.get("transition", "close"),
                          float(p.get("ms", 200)))
    out, rep = OC.apply_filter(sig, sr, amt, p.get("preset", "door"))
    if p.get("wet_room"):
        dims, rt60 = RVX._resolve_preset(p["wet_room"])
        h, _ = RVX.rir(dims, rt60, sr=sr, seed=int(p.get("seed", 0)))
        tail = RVX.convolve(out, h)
        out = np.pad(out, (0, max(0, len(tail) - len(out)))) + float(p.get("wet", 0.2)) * tail
    rep.update({"ok": True, "output": RVX.write_wav(p["out"], out, sr),
                "transition": p.get("transition", "close")})
    return rep


def tool_reverb_zone(p):
    import reverb_zone as RZ
    import reverb_room as RVX
    ffmpeg = p.get("ffmpeg", "ffmpeg")
    sig = RVX.decode(ffmpeg, p["src"], 48000)
    sr = 48000
    ha, ma = RZ.build_ir(p.get("room_a", "studio"), sr, int(p.get("seed", 0)))
    hb, mb = RZ.build_ir(p.get("room_b", "hall"), sr, int(p.get("seed", 0)))
    out, rep = RZ.crossfade(sig, sr, ha, hb, float(p.get("cross_ms", 500)),
                            float(p.get("wet", 0.3)))
    rep.update({"ok": True, "room_a": ma, "room_b": mb,
                "output": RVX.write_wav(p["out"], out, sr)})
    return rep


def tool_beat_grid(p):
    import beat_grid as BG
    rows = BG.load_cues(p.get("cues"))
    bpm = p.get("bpm")
    conf = None
    if p.get("detect_from"):
        bpm, conf = BG.detect_bpm(p.get("ffmpeg", "ffmpeg"), p["detect_from"])
    if bpm is None:
        raise ValueError("bpm or detect_from is required")
    snapped, step = BG.snap(rows, float(bpm), p.get("grid", "1/4"),
                            float(p.get("offset_ms", 0)))
    rep = {"ok": True, "bpm": float(bpm), "confidence": conf,
           "grid": p.get("grid", "1/4"), "step_ms": step, "snapped": snapped}
    if p.get("out_cues"):
        with open(p["out_cues"], "w", encoding="utf-8") as fh:
            json.dump({"bpm": bpm, "grid": p.get("grid", "1/4"),
                       "cues": snapped}, fh, ensure_ascii=False, indent=2)
        rep["out_cues"] = os.path.abspath(p["out_cues"])
    if p.get("click"):
        rep["click"] = BG.click_track(p["click"], float(bpm),
                                      float(p.get("duration_ms", 4000)))
    return rep


def tool_midi_export(p):
    import beat_grid as BG
    import midi_export as ME
    mapping = p.get("mapping")
    if isinstance(mapping, str):
        mapping = json.load(open(mapping, encoding="utf-8"))
    return ME.write_midi(p["out"], BG.load_cues(p.get("cues")),
                         float(p.get("bpm", 120)), int(p.get("ppq", 480)),
                         int(p.get("note", 60)), int(p.get("channel", 9)),
                         mapping, int(p.get("velocity", 100)),
                         float(p.get("duration_ms", 4000)))


def tool_chain(p):
    import reverb_room as RVX
    import spatialize as SPX
    import chain as CH
    op = p.get("op", "describe")
    if op == "describe":
        return {"ok": True, "schema": CH.SCHEMA,
                "ops": ["gain", "fade", "trim", "pad", "reverse", "lowpass",
                        "highpass", "echo", "distortion", "normalize"]}
    spec = p.get("spec")
    if isinstance(spec, str):
        spec = json.load(open(spec, encoding="utf-8"))
    if op == "validate":
        return CH.validate(spec)
    ffmpeg = p.get("ffmpeg", "ffmpeg")
    sig, sr = SPX.decode(ffmpeg, p["src"], 48000)
    out, rep = CH.apply(sig, sr, spec, ffmpeg)
    rep["output"] = RVX.write_wav(p["out"], out, sr)
    return rep


def tool_project_build(p):
    import project_build as PBX
    if p.get("op", "build") == "status":
        import project_workspace as PW
        return PW.status(p["root"])
    return PBX.build(p["root"], p["out"], p.get("target"),
                     not p.get("no_cache", False), p.get("ffmpeg", "ffmpeg"))


def tool_auto_organize(p):
    import auto_organize as AO
    rows = AO.scan(p["source"], p["out"], p.get("ffmpeg", "ffmpeg"),
                   bool(p.get("recursive", False)))
    counts = {"planned": sum(1 for r in rows if r.get("status") == "PLANNED"),
              "duplicates": sum(1 for r in rows if r.get("status") == "DUPLICATE")}
    if p.get("apply"):
        counts.update(AO.apply_plan(rows, p.get("mode", "copy")))
    return {"ok": counts.get("failed", 0) == 0, "dry_run": not p.get("apply"),
            "counts": counts, "rows": rows[:60]}


def tool_cue_sheet(p):
    import beat_grid as BG
    import cue_sheet as CS
    rows = CS.build(BG.load_cues(p.get("cues")), p.get("project", ""),
                    p.get("license", ""), p.get("source", ""),
                    float(p.get("default_length_ms", 500)))
    rep = {"ok": True, "csv": CS.write_csv(p["out"], rows), "rows": len(rows)}
    if p.get("xml"):
        rep["xml"] = CS.write_xml(p["xml"], rows, p.get("project", ""))
    return rep


def tool_release_gate(p):
    import release_gate as RG
    return RG.gate(p["root"], p.get("target", "game"), bool(p.get("deep", False)),
                   p.get("manifest"), p.get("ffmpeg", "ffmpeg"))


def tool_ab_metrics(p):
    import ab_metrics as AB
    a = AB.aggregate(AB.collect(p["a"], p.get("ffmpeg", "ffmpeg")))
    b = AB.aggregate(AB.collect(p["b"], p.get("ffmpeg", "ffmpeg")))
    rep = AB.compare(a, b, float(p.get("tol", 1.0)))
    rep.update({"a": a, "b": b})
    return rep


def tool_library_browser(p):
    import library_browser as LB
    rows = LB.load(p.get("library"), p.get("bank"), p.get("extra_dir"), p["out"])
    doc = LB.build_html(rows, p.get("title", "Sound library browser"))
    os.makedirs(os.path.dirname(os.path.abspath(p["out"])) or ".", exist_ok=True)
    with open(p["out"], "w", encoding="utf-8") as fh:
        fh.write(doc)
    return {"ok": True, "file": os.path.abspath(p["out"]),
            "entries": len(rows), "bytes": len(doc.encode("utf-8"))}


def tool_library_lint(p):
    import library_lint as LL
    return LL.lint(p["library"], p.get("check_orphans", True))


def tool_search_index(p):
    import search_index as SI
    op = p.get("op", "status")
    index = p["index"]
    if op == "build":
        return SI.build(p.get("ffmpeg", "ffmpeg"), index, p.get("library"),
                        p.get("bank", False), p.get("dirs"), p.get("force", False))
    if op == "query":
        return SI.query(p.get("ffmpeg", "ffmpeg"), index, p["reference"],
                        p.get("limit", 10), p.get("explain", True))
    return SI.status(index)


def tool_script_to_foley(p):
    import script_to_foley as SF
    rep = SF.scan(p["text"], p.get("pace_cjk", 5.0), p.get("pace_en", 2.8),
                  p.get("gap_ms", 350), p.get("offset_ms", 0), p.get("length_ms"),
                  p.get("gain_db", 0.0), p.get("source", "bank"), p.get("per_line", 2))
    if p.get("validate"):
        rep["validation"] = SF.validate_cues(rep["design"])
    return rep


def tool_filename_normalize(p):
    import filename_normalize as FN
    rep = FN.plan(p["source"], p.get("mode", "slug"), p.get("recursive", False),
                  p.get("only_audio", True))
    if p.get("apply"):
        rep = FN.apply(rep, "copy" if p.get("copy") else "rename",
                       p.get("destination"), p.get("map_out"))
    return rep


def tool_pack_delta(p):
    import pack_delta as PD
    rep = PD.diff(p["old"], p["new"])
    if p.get("emit"):
        rep["emission"] = PD.emit(rep, p["emit"], p.get("manifest"))
    return rep


def tool_qa_report(p):
    import qa_report as QR
    if p.get("run"):
        import subprocess
        proc = subprocess.run([sys.executable, os.path.join(HERE, "smoke_test.py")],
                              capture_output=True, text=True)
        text = proc.stdout + "\n" + proc.stderr
    elif p.get("log_text"):
        text = p["log_text"]
    else:
        text = open(p["log"], encoding="utf-8", errors="replace").read()
    rep = QR.parse(text)
    doc = QR.html_report(rep, p.get("title", "SFX QA report"))
    os.makedirs(os.path.dirname(os.path.abspath(p["out"])) or ".", exist_ok=True)
    with open(p["out"], "w", encoding="utf-8") as fh:
        fh.write(doc)
    return {"ok": rep["verdict"] != "FAIL", "verdict": rep["verdict"],
            "summary": rep["summary"], "html": os.path.abspath(p["out"]),
            "bytes": len(doc.encode("utf-8"))}


def tool_audio_watermark(p):
    import audio_watermark as WM
    if p.get("op", "embed") == "embed":
        return WM.embed(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"], p.get("key"),
                        p.get("seed", 20261203), p.get("strength", 0.15),
                        p.get("bits", 48))
    return WM.detect(p.get("ffmpeg", "ffmpeg"), p["path"], p.get("key"),
                     p.get("threshold", 0.5))


def tool_eq_designer(p):
    import eq_designer as EQ
    spec = p["spec"] if isinstance(p["spec"], dict) else \
        json.load(open(p["spec"], encoding="utf-8"))
    if p.get("op", "design") == "design":
        return EQ.design(spec, p.get("sr", 48000), p.get("svg"), p.get("csv"))
    return EQ.apply_eq(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"], spec,
                       p.get("sr", 48000))


def tool_phase_align(p):
    import phase_align as PA
    targets = p["targets"] if isinstance(p["targets"], list) else [p["targets"]]
    return PA.align(p.get("ffmpeg", "ffmpeg"), p["reference"], targets,
                    p.get("max_lag_ms", 500.0), p.get("out_dir"))


def tool_dynamic_range(p):
    import dynamic_range as DR
    return DR.render(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"],
                     mode=p.get("mode", "compressor"),
                     threshold_db=p.get("threshold_db", -18.0),
                     ratio=p.get("ratio", 4.0), knee_db=p.get("knee_db", 6.0),
                     attack_ms=p.get("attack_ms", 5.0),
                     release_ms=p.get("release_ms", 120.0),
                     makeup_db=p.get("makeup_db", 0.0), log_csv=p.get("log_csv"))


def tool_ir_import(p):
    import ir_import as IR
    if p.get("op", "normalise") == "normalise":
        return IR.normalise(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"],
                            p.get("trim_silence", True), p.get("remove_dc", True),
                            p.get("peak_dbfs", -1.0), p.get("max_seconds", 8.0))
    return IR.convolve(p.get("ffmpeg", "ffmpeg"), p["src"], p["ir"], p["dst"],
                       p.get("wet", 0.3), p.get("dry", 1.0))


def tool_audio_stats(p):
    import audio_stats as AST
    paths = p["paths"] if isinstance(p["paths"], list) else [p["paths"]]
    rows = AST.collect(paths, p.get("ffmpeg", "ffmpeg"))
    rep = AST.summarise(rows, p.get("z", 2.0))
    if p.get("csv"):
        AST.write_csv(rows, p["csv"])
        rep["csv"] = os.path.abspath(p["csv"])
    return rep



def tool_hrtf(p):
    import hrtf as H
    op = p.get("op", "probe")
    if op == "demo":
        return H.make_demo(p["out"], p.get("positions", 12), p.get("sr", 48000))
    if op == "report":
        ds = H.load_dataset(p.get("dir"))
        if not ds:
            import spatialize as SP
            import inspect_audio as IA
            sig, sr = IA.decode(p.get("ffmpeg", "ffmpeg"), p["src"], 48000)
            _, _, rep = SP.render(sig, sr, p["azimuth"], p.get("elevation", 0.0))
            return {"ok": True, "mode": "analytic_fallback", "cues": rep}
        pair = H.select_pair(ds, p["azimuth"], p.get("elevation", 0.0),
                             p.get("interpolate", False))
        return {"ok": True, "mode": "hrtf", "dataset": ds["dir"],
                "azimuth_deg": pair["azimuth_deg"],
                "elevation_deg": pair["elevation_deg"],
                "weights": pair["weights"], "sources": pair["sources"]}
    if op == "place":
        return H.render(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"],
                        p["azimuth"], p.get("elevation", 0.0), p.get("dir"),
                        p.get("interpolate", False), p.get("room", "none"),
                        p.get("seed", 0))
    return H.probe(p.get("dir"))


def tool_robust_watermark(p):
    import robust_watermark as RW
    op = p.get("op", "detect")
    if op == "embed":
        return RW.embed(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"], p["hex"],
                        p.get("seed", 20261203), p.get("strength", 0.35),
                        p.get("repeats", 9))
    if op == "sweep":
        return RW.sweep(p.get("ffmpeg", "ffmpeg"), p["src"], p["hex"],
                        p.get("seed", 20261203))
    return RW.detect(p.get("ffmpeg", "ffmpeg"), p["src"], p["hex"],
                     p.get("seed", 20261203), p.get("repeats", 9))


def tool_ambience_long(p):
    import ambience_long as AL
    if p.get("op", "render") == "presets":
        return {"ok": True, "presets": list(AL.PRESETS)}
    d = AL.build_design(p.get("preset", "rain"), p.get("duration", 120.0),
                        p.get("loop", False), p.get("density", 1.0),
                        p.get("seed", 20261203), p.get("lufs", -20.0),
                        p.get("sr", 48000))
    if p.get("op") == "report":
        return {"ok": True, "design": d}
    return AL.render(d, p["dst"])


def tool_daw_export(p):
    import daw_export as DE
    if p.get("op", "export") == "inspect":
        return DE.inspect(p["file"])
    cues = p["cues"] if isinstance(p["cues"], list) else json.loads(p["cues"])
    if p.get("format", "fcp7") == "omfcsv":
        return DE.export_omfcsv(cues, p["dst"])
    return DE.export_fcp7(cues, p["dst"], p.get("name", "sfx_sequence"),
                          p.get("fps", 24.0), p.get("audio_root"),
                          p.get("copy_audio"))



def tool_contract_test(p):
    import contract_test as CT
    if p.get("op", "run") == "example":
        return CT._example()
    if p.get("op") == "auto":
        out = CT.auto_contract(p["root"], p.get("ffmpeg", "ffmpeg"))
        out["ok"] = True
        return out
    contract = p["contract"] if isinstance(p["contract"], dict)                else json.loads(p["contract"])
    return CT.run(contract, p.get("root", "."), p.get("ffmpeg", "ffmpeg"),
                  p.get("strict", False))


def tool_audibility(p):
    import audibility as AU
    if p.get("op", "analyse") == "bands":
        return {"ok": True, "bands": [{"index": i, "low_hz": AU.EDGES[i],
                                       "high_hz": AU.EDGES[i + 1]}
                                      for i in range(24)]}
    masks = p.get("masks") or []
    if isinstance(masks, str):
        masks = [masks]
    synthetic = None
    if p.get("mask_type"):
        synthetic = (p["mask_type"], p.get("mask_db", -10.0))
    return AU.analyse(p.get("ffmpeg", "ffmpeg"), p["sfx"], masks,
                      p.get("gain_db", 0.0), synthetic)


def tool_sfx_bom(p):
    import sfx_bom as BOM
    op = p.get("op", "build")
    if op == "build":
        return BOM.build(p["root"], p.get("note", ""))
    doc = p["bom"] if isinstance(p["bom"], dict) else json.load(open(p["bom"], encoding="utf-8"))
    if op == "query":
        return BOM.query(doc, p.get("sha"), p.get("file"), p.get("license"))
    if op == "impact":
        return BOM.impact(doc, p["source"])
    if op == "verify":
        return BOM.verify(doc, p.get("root"))
    return BOM.summary(doc)


def tool_capsule(p):
    import capsule as CP
    op = p.get("op", "inspect")
    if op == "freeze":
        return CP.freeze(p["design"], p["dst"], p.get("assets"), p.get("scripts"),
                         p.get("command"), p.get("note", ""))
    if op == "replay":
        return CP.replay(p["capsule"], p.get("work"), p.get("ffmpeg", "ffmpeg"))
    if op == "verify":
        return CP.verify(p["capsule"], p["audio"])
    return CP.inspect_capsule(p["capsule"])


def tool_semantic_diff(p):
    import semantic_diff as SD
    if p.get("op", "files") == "pack":
        return SD.pack_diff(p["old_dir"], p["new_dir"], p.get("ffmpeg", "ffmpeg"))
    return SD.files_diff(p["old"], p["new"], p.get("ffmpeg", "ffmpeg"))


def tool_coverage_planner(p):
    import coverage_planner as CP2
    if p.get("op", "plan") == "example":
        return CP2._example() if hasattr(CP2, "_example") else                {"ok": True, "hint": "use CLI: coverage_planner.py example"}
    if p.get("op") == "table":
        return CP2.write_table(p["plan"], p["dst"]) or {"ok": True, "file": p["dst"]}
    items = p["items"] if isinstance(p["items"], list) else json.loads(p["items"])
    out = CP2.plan(items, p.get("library"), p.get("bank"), p.get("min_score", 0.25))
    if p.get("seds_out"):
        doc = CP2.to_seds(out)
        with open(p["seds_out"], "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
        out["seds_out"] = os.path.abspath(p["seds_out"])
    return out


def tool_fault_injection(p):
    import fault_injection as FI
    op = p.get("op", "sweep")
    if op == "mutations":
        return {"ok": True, "mutations": sorted(FI.MUTATIONS)}
    if op == "apply":
        return FI.apply(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"],
                        p["mutation"])
    c = p["contract"] if isinstance(p["contract"], dict) else p["contract"]
    return FI.sweep(p.get("ffmpeg", "ffmpeg"), p["src"], c,
                    p.get("out"), p.get("mutations"))


def tool_accessibility(p):
    import accessibility as AC2
    op = p.get("op", "audit")
    if op == "profiles":
        return {"ok": True, "profiles": AC2.profiles()}
    files = p.get("files") or []
    if isinstance(files, str):
        files = [files]
    if op == "simulate":
        return AC2.apply(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"],
                         p.get("profile", "presbycusis_moderate"))
    if op == "matrix":
        return AC2.matrix(p.get("ffmpeg", "ffmpeg"), files,
                          p.get("profile", "presbycusis_moderate"))
    return AC2.audit(p.get("ffmpeg", "ffmpeg"), files,
                     p.get("profile", "presbycusis_moderate"))


def tool_collision_analysis(p):
    import collision_analysis as CA
    op = p.get("op", "analyse")
    if op == "example":
        return {"ok": True, "example": CA._example()}
    if op == "table":
        return CA.write_table(p["report"], p["dst"])
    doc = p["doc"] if isinstance(p["doc"], dict) else json.load(open(p["doc"], encoding="utf-8"))
    return CA.analyse(p.get("ffmpeg", "ffmpeg"), doc, p.get("root", "."),
                      p.get("voice_budget", 16))


def tool_sonic_map(p):
    import sonic_map as SM
    op = p.get("op", "map")
    if op == "svg":
        return SM.write_svg(p["report"], p["dst"])
    files = p.get("files") or []
    if isinstance(files, str):
        files = [files]
    rep = SM.build(p.get("ffmpeg", "ffmpeg"), files, p.get("grid", 12),
                   p.get("top", 8))
    if op == "gaps":
        return {"ok": rep.get("ok"), "clips": rep.get("clips"),
                "sparsity": rep.get("sparsity"),
                "empty_cells": rep.get("empty_cells"),
                "gaps": rep.get("gaps"), "error": rep.get("error")}
    if p.get("svg"):
        rep["svg"] = SM.write_svg(rep, p["svg"])
    return rep


def tool_size_optimizer(p):
    import size_optimizer as SO
    op = p.get("op", "optimise")
    if op == "candidates":
        return {"ok": True, "candidates": SO.candidates()}
    if op == "report":
        return SO.report(p["result"], p.get("top", 5))
    return SO.optimise(p.get("ffmpeg", "ffmpeg"), p.get("files") or [],
                       p["out"], p.get("target_lufs"),
                       p.get("max_dist", 0.22), p.get("dirs"),
                       p.get("max_candidates"))


def tool_discriminability(p):
    import discriminability as DS
    op = p.get("op", "files")
    files = p.get("files") or []
    if isinstance(files, str):
        files = [files]
    if op == "files":
        return DS.files(p.get("ffmpeg", "ffmpeg"), p["a"], p["b"])
    if op == "matrix":
        return DS.matrix(p.get("ffmpeg", "ffmpeg"), files, p["dst"])
    return DS.pack(p.get("ffmpeg", "ffmpeg"), files, p.get("top", 10))


def tool_spectrum_allocator(p):
    import spectrum_allocator as SA
    op = p.get("op", "allocate")
    if op == "example":
        return {"ok": True, "example": SA._example()}
    if op == "report":
        return SA.report(p["plan"], p["dst"])
    doc = p["doc"] if isinstance(p["doc"], dict) else json.load(open(p["doc"], encoding="utf-8"))
    out = SA.allocate(doc)
    if p.get("out"):
        with open(p["out"], "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    return out


def tool_spatial_verify(p):
    import spatial_verify as SV
    op = p.get("op", "verify")
    if op == "sweep":
        return SV.sweep(p.get("ffmpeg", "ffmpeg"), p["mono"],
                        p.get("angles"), p.get("out"))
    if op == "measure":
        return SV.measure(p.get("ffmpeg", "ffmpeg"), p["file"])
    return SV.verify(p.get("ffmpeg", "ffmpeg"), p["file"], p["target"],
                     p.get("tolerance", 15.0))


def tool_memory_budget(p):
    import memory_budget as MB
    op = p.get("op", "analyse")
    if op == "example":
        return {"ok": True, "example": MB._example()}
    if op == "table":
        return MB.write_table(p["report"], p["dst"])
    doc = p["doc"] if isinstance(p["doc"], dict) else json.load(open(p["doc"], encoding="utf-8"))
    return MB.analyse(p.get("ffmpeg", "ffmpeg"), doc, p.get("root", "."),
                      p.get("budget_kb", 2048.0))


def tool_device_response(p):
    import device_response as DR
    op = p.get("op", "audit")
    if op == "devices":
        return {"ok": True, "devices": DR.devices()}
    files = p.get("files") or []
    if isinstance(files, str):
        files = [files]
    if op == "simulate":
        return DR.apply(p.get("ffmpeg", "ffmpeg"), p["src"], p["dst"],
                        p.get("device", "phone_speaker"))
    return DR.audit(p.get("ffmpeg", "ffmpeg"), files,
                    p.get("device", "phone_speaker"))


def tool_describe_sfx(p):
    import describe_sfx as DX
    op = p.get("op", "describe")
    if op == "batch":
        return DX.batch(p.get("ffmpeg", "ffmpeg"), p.get("files") or [], p.get("out"))
    if op == "seds":
        return DX.seds(p.get("ffmpeg", "ffmpeg"), p["file"],
                       p.get("name"), p.get("out"))
    return DX.describe(p.get("ffmpeg", "ffmpeg"), p["file"])


def tool_gain_staging(p):
    import gain_staging as GS
    op = p.get("op", "plan")
    if op == "example":
        return {"ok": True, "example": GS._example()}
    if op == "table":
        return GS.write_table(p["report"], p["dst"])
    doc = p["doc"] if isinstance(p["doc"], dict) else json.load(open(p["doc"], encoding="utf-8"))
    return GS.plan(p.get("ffmpeg", "ffmpeg"), doc, p.get("root", "."),
                   p.get("floor", -30.0), p.get("ceiling", -12.0))


def tool_scorecard(p):
    import scorecard as SC
    if p.get("op", "score") == "radar":
        return SC.radar(p["report"], p["dst"])
    files = (p.get("files") or [])[:p.get("limit", 12)]
    return SC._score(p.get("ffmpeg", "ffmpeg"), files)


def tool_artifact_detector(p):
    import artifact_detector as AD
    if p.get("dir"):
        return AD.scan_dir(p.get("ffmpeg", "ffmpeg"), p["dir"],
                           p.get("limit", 40))
    return AD.scan(p.get("ffmpeg", "ffmpeg"), p["file"])


def tool_changelog(p):
    import changelog as CL
    if p.get("op", "write") == "from-dirs":
        import semantic_diff as SD2
        d = SD2.pack_diff(p["old"], p["new"], p.get("ffmpeg", "ffmpeg"))
        return CL.write(d, p["dst"], p.get("title", "Sound pack changes"))
    return CL.write(p["diff"], p["dst"], p.get("title", "Sound pack changes"))


def tool_variation_audit(p):
    import variation_audit as VA
    if p.get("op", "audit") == "table":
        return VA.write_table(p["report"], p["dst"])
    return VA.audit(p.get("ffmpeg", "ffmpeg"), p.get("files") or [])


def tool_voice_scheduler(p):
    import voice_scheduler as VS
    return VS.simulate(p.get("events") or [], p.get("voices", 8),
                       p.get("policy", "priority"), bool(p.get("steal")),
                       p.get("age_bias", 0.0), p.get("max_per_group", 0))


def tool_transient_fidelity(p):
    import transient_fidelity as TF
    return TF.compare(p.get("ffmpeg", "ffmpeg"), p["original"], p["encoded"],
                      p.get("sr", 48000), p.get("window_ms", 20.0),
                      p.get("tol", 0.25))


def tool_headroom_planner(p):
    import headroom_planner as HP
    return HP.plan(p.get("cues") or [], p.get("ceiling", -1.5),
                   p.get("headroom", 1.5), p.get("max_gain", 6.0))


def tool_caption_timing(p):
    import caption_timing as CT
    res = CT.build(p.get("cues") or [], p.get("min_importance", 0),
                   p.get("min_duration_ms", 80), p.get("style", "bracket"))
    if p.get("format"):
        res["text"] = CT.render(res, p["format"])
    return res


def tool_pan_law(p):
    import pan_law as PL
    if p.get("op") == "render":
        return PL.render(p["dst"], p.get("law", "constant_power"),
                         p.get("sr", 48000), p.get("seconds", 0.5))
    return PL.report(p.get("law", "constant_power"))


def tool_loudness_drift(p):
    import loudness_drift as LD
    return LD.compare(p["old_dir"], p["new_dir"], p.get("ffmpeg", "ffmpeg"),
                      p.get("threshold", 1.0))


def tool_room_from_reference(p):
    import room_from_reference as RF
    if p.get("op", "match") == "measure":
        sig = RF.decode(p.get("ffmpeg", "ffmpeg"), p["reference"],
                        p.get("sr", 48000))
        m = RF.measure(sig, p.get("sr", 48000))
        if m.get("ok"):
            m["preset"] = RF.closest_preset(m["rt60_est_s"], m["brightness_db"])
        return m
    return RF.match(p.get("ffmpeg", "ffmpeg"), p["reference"], p["cue"],
                    p["dst"], p.get("sr", 48000), p.get("wet"),
                    p.get("seed", 0))


def tool_sample_accuracy(p):
    import sample_accuracy as SA
    rates = p.get("rates") or [48000, 22050, 16000, 8000]
    return SA.evaluate(p.get("ffmpeg", "ffmpeg"), p["file"], rates,
                       p.get("bits", 16), p.get("sr", 48000))


def tool_phase_coherence(p):
    import phase_coherence as PC
    l, r = PC.decode_stereo(p.get("ffmpeg", "ffmpeg"), p["file"],
                            p.get("sr", 48000))
    return PC.analyse(l, r, p.get("sr", 48000))


def tool_bark_mask_budget(p):
    import bark_mask_budget as BM
    return BM.budget(p.get("cues") or [], p.get("threshold", 8.0))


def tool_trigger_rate_limit(p):
    import trigger_rate_limit as TR
    return TR.analyse(p.get("events") or [], p.get("default_gap", 120),
                      p.get("custom") or {})


def tool_exposure_dose(p):
    import exposure_dose as ED
    return ED.analyse(p.get("events") or [], p.get("level_db", 75.0),
                      p.get("hours", 8.0), bool(p.get("pack")),
                      p.get("reference", 85.0), p.get("exchange", 3.0))


def tool_quality_badge(p):
    import quality_badge as QB
    return {"ok": True, "svg": QB.render(p.get("score", 0),
            p.get("lufs_drift"), p.get("masking"), p.get("license_pass"),
            p.get("license_total"), p.get("title", "SFX PACK"))}


def tool_retrieval_confidence(p):
    import retrieval_confidence as RC
    if p.get("op", "assess") == "cache":
        if p.get("get"):
            return RC.cache_get(p["dir"], p["query"])
        return RC.cache_set(p["dir"], p["query"], p.get("value"),
                            p.get("path"), p.get("decision"))
    return RC.assess(p.get("query", ""), p.get("candidates") or [],
                     p.get("threshold", 0.6), bool(p.get("commercial")))


def tool_index_maintenance(p):
    import index_maintenance as IM
    if p.get("op", "audit") == "plan":
        return IM.plan(p["index"], p.get("dirs") or [])
    return IM.audit(p["index"], p.get("dirs") or [], bool(p.get("verify_hash")))


def tool_ambiguity(p):
    import ambiguity as AM
    return AM.score(p.get("text", ""))


def tool_synthesizability(p):
    import synthesizability as SY
    doc = p.get("doc")
    if doc is None and p.get("path"):
        with open(p["path"], encoding="utf-8") as f:
            doc = json.load(f)
    return SY.grade(doc or {}, bool(p.get("strict")))


def tool_variation_constraints(p):
    import variation_constraints as VC
    return VC.check(p.get("ffmpeg", "ffmpeg"), p.get("files") or [],
                    p.get("lower", 0.08), p.get("upper", 0.55))


def tool_layer_alignment(p):
    import layer_alignment as LA
    return LA.analyse(p.get("ffmpeg", "ffmpeg"), p.get("files") or [],
                      p.get("reference"))


def tool_spatial_ci(p):
    import spatial_ci as SCI
    if p.get("op", "sweep") == "distance":
        ds = p.get("distances") or [1.0, 2.0, 4.0]
        return SCI.distance_series(p.get("ffmpeg", "ffmpeg"), p["src"],
                                   p.get("azimuth", 40.0), ds)
    azs = p.get("azimuths") or [-60, -30, 0, 30, 60]
    return SCI.sweep(p.get("ffmpeg", "ffmpeg"), p["file"], azs,
                     p.get("repeats", 5))


def tool_reverb_calibration(p):
    import reverb_calibration as RCAL
    dims = tuple(p.get("dims") or [8.0, 6.0, 3.0])
    return RCAL.calibrate(p.get("rt60", 1.0), dims, p.get("sr", 48000),
                          p.get("seed", 0))


def tool_gate_profiles(p):
    import gate_profiles as GP
    if p.get("op", "check") == "list":
        return {"ok": True, "version": GP.VERSION, "profiles": GP.PROFILES}
    return GP.check(p.get("report") or {}, p.get("profile", "internal"))


def tool_watermark_fec(p):
    import watermark_fec as WF
    op = p.get("op", "encode")
    if op == "decode":
        return WF.decode(p["coded"], p.get("repeat", 3))
    if op == "sweep":
        return WF.sweep(p.get("ffmpeg", "ffmpeg"), p["file"], p["hex"])
    return WF.encode(p["hex"], p.get("repeat", 3))


def tool_ab_confidence(p):
    import ab_confidence as AC
    return AC.compare(p.get("a") or {}, p.get("b") or {},
                      p.get("key", "lufs"), p.get("seed", 42),
                      practical=p.get("practical", 1.0))


def tool_benchmark_strata(p):
    import benchmark_strata as BS
    return BS.stratify(p.get("golden") or {}, p.get("min_cases", 1))


def tool_score_explain(p):
    import score_explain as SE
    return SE.explain(p.get("axes") or {}, p.get("weights") or {})


def tool_artifact_calibration(p):
    import artifact_calibration as ACAL
    return ACAL.calibrate(p.get("threshold", 0.5), p.get("ffmpeg", "ffmpeg"))


def tool_measured_data(p):
    import measured_data as MD
    if p.get("op", "status") == "import":
        return MD.import_data(p["kind"], p["src"])
    return MD.status(p.get("base"))


def tool_open_console(p):
    """Open (or focus) the standalone desktop console window."""
    import launch_ui as LU
    op = (p.get("op") or "open").lower()
    if op == "status":
        state = LU.running_state()
        return {"ok": True, "running": bool(state),
                "pid": (state or {}).get("pid")}
    if op == "close":
        return LU.close()
    return LU.launch(tab=p.get("tab"), select=p.get("select"),
                     wait=bool(p.get("wait", True)))


TOOLS = {
    "list_sounds": {
        "description": "Search curated CC0 clips plus the 260-entry procedural design bank.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string"}, "family": {"type": "string"},
            "commercial": {"type": "boolean"}, "limit": {"type": "integer"},
            "include_bank": {"type": "boolean"}}},
        "handler": tool_list_sounds,
    },
    "resolve_sound": {
        "description": "Resolve a sound by intent; returns an existing, bank-rendered, or generated file.",
        "inputSchema": {"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string"}, "commercial": {"type": "boolean"},
            "realistic": {"type": "boolean"}, "use_bank": {"type": "boolean"},
            "duration": {"type": "number"}, "provider": {"type": "string"},
            "output": {"type": "string"}, "no_write_back": {"type": "boolean"},
            "semantic": {"type": "boolean"}, "sr": {"type": "integer"},
            "loudness": {"type": "number"}}},
        "handler": tool_resolve_sound,
    },
    "inspect_audio": {
        "description": "Measure audio features; describe/compare/rank files acoustically.",
        "inputSchema": {"type": "object", "properties": {
            "mode": {"type": "string", "enum": ["describe", "compare", "rank", "pick"]},
            "file": {"type": "string"}, "a": {"type": "string"}, "b": {"type": "string"},
            "reference": {"type": "string"}, "candidates": {"type": "array",
                                                            "items": {"type": "string"}},
            "limit": {"type": "integer"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_inspect_audio,
    },
    "check_audio": {
        "description": "Delivery gate: verify loudness, true peak and minimum duration.",
        "inputSchema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string"}, "lufs": {"type": "number"},
            "tol": {"type": "number"}, "max_tp": {"type": "number"},
            "min_ms": {"type": "number"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_check_audio,
    },
    "validate_seds": {
        "description": "Preflight a SEDS design (schema + semantic checks) before synthesis.",
        "inputSchema": {"type": "object", "properties": {
            "design": {"type": "object"}, "path": {"type": "string"}}},
        "handler": tool_validate_seds,
    },
    "synthesize_seds": {
        "description": "Render a SEDS design to master/delivery WAVs with optional ffmpeg verification.",
        "inputSchema": {"type": "object", "properties": {
            "design": {"type": "object"}, "path": {"type": "string"},
            "out": {"type": "string"}, "verify": {"type": "boolean"},
            "manifest": {"type": "boolean"}, "ogg": {"type": "boolean"},
            "incremental": {"type": "boolean"}, "force": {"type": "boolean"}}},
        "handler": tool_synthesize_seds,
    },
    "postprocess": {
        "description": "EBU R128 normalize, convert format, or stamp provenance metadata.",
        "inputSchema": {"type": "object", "properties": {
            "operation": {"type": "string", "enum": ["normalize", "convert", "tag"]},
            "src": {"type": "string"}, "out": {"type": "string"},
            "to": {"type": "string"}, "normalize": {"type": "boolean"},
            "lufs": {"type": "number"}, "tp": {"type": "number"},
            "license": {"type": "string"}, "source": {"type": "string"},
            "id": {"type": "string"}, "title": {"type": "string"},
            "artist": {"type": "string"}, "comment": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_postprocess,
    },
    "convert_format": {
        "description": "Convert SFX between all common audio formats; lists locally available codecs and probes sources.",
        "inputSchema": {"type": "object", "properties": {
            "operation": {"type": "string", "enum": ["convert", "list", "probe"]},
            "src": {"type": "string"}, "file": {"type": "string"},
            "to": {"type": "string"}, "out": {"type": "string"},
            "format": {"type": "string"}, "json": {"type": "boolean"},
            "bitrate": {"type": "string"}, "quality": {"type": "integer"},
            "sample_rate": {"type": "integer"}, "channels": {"type": "integer"},
            "overwrite": {"type": "boolean"}, "dry_run": {"type": "boolean"},
            "manifest": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_convert_format,
    },
    "compose_audio": {
        "description": "Place several sounds on one timeline (offsets, gain, fade, repeat) and render one WAV.",
        "inputSchema": {"type": "object", "properties": {
            "design": {"type": "object"}, "path": {"type": "string"},
            "out": {"type": "string"}, "lufs": {"type": "number"}}},
        "handler": tool_compose_audio,
    },
    "batch_resolve": {
        "description": "Resolve a list of requirements into a sound pack with manifest.csv.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string"}, "queries": {"type": "array",
                                                     "items": {"type": "string"}},
            "presets": {"type": "array", "items": {"type": "string"}},
            "out_dir": {"type": "string"}, "library": {"type": "string"},
            "commercial": {"type": "boolean"}, "duration": {"type": "number"},
            "provider": {"type": "string"}, "use_bank": {"type": "boolean"},
            "realistic": {"type": "boolean"}, "write_back": {"type": "boolean"},
            "tag": {"type": "boolean"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_batch_resolve,
    },
    "license_audit": {
        "description": "Audit commercial readiness and provenance of a library and/or delivery folder.",
        "inputSchema": {"type": "object", "properties": {
            "library": {"type": "string"}, "dir": {"type": "string"},
            "delivery_only": {"type": "boolean"}, "strict": {"type": "boolean"}}},
        "handler": tool_license_audit,
    },
    "library_stats": {
        "description": "Counts, licences, bank families and connector availability (no keys).",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_library_stats,
    },
    "alter_audio": {
        "description": "Apply natural-language DSP offsets (brighter/darker/longer/softer/reverb, 更亮 更长) with before/after measurement.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "offsets": {"type": "array", "items": {"type": "string"}},
            "phrases": {"type": "string"}, "preset": {"type": "string"},
            "amount": {"type": "number"}, "lufs": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_alter_audio,
    },
    "semantic_info": {
        "description": "Report the active text-embedding backend (onnx/st/hash) and dimension.",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_semantic_info,
    },
    "make_variations": {
        "description": "Derive N deterministic, measured variations of one clip for game audio (pitch/tempo/EQ/gain).",
        "inputSchema": {"type": "object", "required": ["src"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "count": {"type": "integer"}, "seed": {"type": "integer"},
            "preset": {"type": "string", "enum": ["subtle", "game", "wide"]},
            "lufs": {"type": "number"}, "tp": {"type": "number"},
            "normalize": {"type": "boolean"},
            "include_original": {"type": "boolean"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_variations,
    },
    "make_loop": {
        "description": "Find a seamless loop point and crossfade the seam; reports seam quality.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "crossfade_ms": {"type": "number"}, "start_ms": {"type": "number"},
            "end_ms": {"type": "number"}, "lufs": {"type": "number"},
            "search_fraction": {"type": "number"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_loopify,
    },
    "fingerprint_compare": {
        "description": "Perceptual duplicate detection: hash/compare files or scan a list for near-duplicates.",
        "inputSchema": {"type": "object", "required": [], "properties": {
            "mode": {"type": "string", "enum": ["hash", "compare", "scan"]},
            "file": {"type": "string"}, "a": {"type": "string"},
            "b": {"type": "string"}, "files": {"type": "array",
                                               "items": {"type": "string"}},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_dedupe,
    },
    "auto_tag": {
        "description": "Infer scene tags/keywords from audio; optionally register the clip into the library.",
        "inputSchema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string"}, "id": {"type": "string"},
            "library": {"type": "string"}, "license": {"type": "string"},
            "source": {"type": "string"}, "apply": {"type": "boolean"},
            "dedupe": {"type": "boolean"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_auto_tag,
    },
    "feedback": {
        "description": "Record accept/reject decisions for a query, view stats, or reset learned preferences.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"type": "string", "enum": ["accept", "reject", "stats", "reset"]},
            "query": {"type": "string"}, "id": {"type": "string"},
            "weight": {"type": "number"}, "library": {"type": "string"},
            "confirm": {"type": "boolean"}}},
        "handler": tool_feedback,
    },
    "pack_qa": {
        "description": "Audit a pack for loudness outliers, peak/DC/clipping and sample-rate mismatches; optionally repair into a separate folder.",
        "inputSchema": {"type": "object", "properties": {
            "dirs": {"type": "array", "items": {"type": "string"}},
            "manifest": {"type": "string"}, "target_lufs": {"type": "number"},
            "tol": {"type": "number"}, "fix": {"type": "boolean"},
            "fix_dir": {"type": "string"}, "target_sr": {"type": "integer"},
            "tp": {"type": "number"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_pack_qa,
    },
    "benchmark": {
        "description": "Replay a fixed multilingual golden set against lexical, semantic and bank retrieval; reports MRR/nDCG and false accepts.",
        "inputSchema": {"type": "object", "properties": {
            "library": {"type": "string"}, "bank": {"type": "string"}}},
        "handler": tool_benchmark,
    },
    "layer_stack": {
        "description": "Render a composite SFX from simultaneous layers with per-layer gain/pan/EQ/offset and a shared compressor/limiter bus.",
        "inputSchema": {"type": "object", "required": ["out"], "properties": {
            "design": {"type": "object"}, "path": {"type": "string"},
            "out": {"type": "string"}, "library": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_layer_stack,
    },
    "export_profiles": {
        "description": "Export a pack in engine-ready formats/naming: unity, unreal, fmod, wwise, web, mobile.",
        "inputSchema": {"type": "object", "required": ["out"], "properties": {
            "dirs": {"type": "array", "items": {"type": "string"}},
            "manifest": {"type": "string"}, "library": {"type": "string"},
            "out": {"type": "string"}, "profile": {"type": "string"},
            "lufs": {"type": "number"}, "tp": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_export_profiles,
    },
    "nl_to_seds": {
        "description": "Turn natural-language demands into a SEDS design document (pitch/timbre/duration/loudness), deterministic and offline.",
        "inputSchema": {"type": "object", "properties": {
            "texts": {"type": "array", "items": {"type": "string"}},
            "text": {"type": "string"}, "module": {"type": "string"},
            "platform": {"type": "string"}, "out": {"type": "string"}}},
        "handler": tool_nl_to_seds,
    },
    "html_preview": {
        "description": "Build an offline HTML audition page with waveforms/spectrum for a folder of sounds.",
        "inputSchema": {"type": "object", "required": ["dirs", "out"], "properties": {
            "dirs": {"type": "array", "items": {"type": "string"}},
            "out": {"type": "string"}, "title": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_html_preview,
    },
    "sfx_family": {
        "description": "Expand a recipe + parameter axes (pitch/rumble/etc.) into a rendered SFX family; reports which axes actually change the sound.",
        "inputSchema": {"type": "object", "properties": {
            "design": {"type": "object"}, "recipe": {"type": "string"},
            "base": {"type": "object"}, "axes": {"type": "array"},
            "family": {"type": "string"}, "base_id": {"type": "string"},
            "render": {"type": "boolean"}, "render_dir": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_sfx_family,
    },
    "transmit": {
        "description": "Give a clip transmission character: phone, radio, tinny, lo-fi, megaphone; loudness auto-matches source.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "preset": {"type": "string"}, "amount": {"type": "number"},
            "lufs": {"type": "number"}, "tp": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_transmit,
    },
    "cluster_sounds": {
        "description": "Group a folder of sounds by acoustic character; flag near-duplicates, misfiled names and singletons near a family.",
        "inputSchema": {"type": "object", "required": ["dirs"], "properties": {
            "dirs": {"type": "array", "items": {"type": "string"}},
            "min_similarity": {"type": "number"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_cluster_sounds,
    },
    "spectrogram": {
        "description": "Export a spectrogram or waveform PNG from an audio file (magma/viridis/cool palettes, optional title).",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "type": {"type": "string"}, "width": {"type": "number"},
            "height": {"type": "number"}, "palette": {"type": "string"},
            "legend": {"type": "boolean"}, "title": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_spectrogram,
    },
    "spatialize": {
        "description": "Place a mono clip in 3D space: ITD/ILD, pinna, distance, air absorption, early reflections; outputs binaural stereo (place or sweep).",
        "inputSchema": {"type": "object", "required": ["src"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "mode": {"type": "string", "enum": ["place", "sweep"]},
            "out_dir": {"type": "string"}, "steps": {"type": "integer"},
            "azimuth": {"type": "number"}, "elevation": {"type": "number"},
            "distance": {"type": "number"},
            "room": {"type": "string", "enum": ["none", "small", "studio", "hall"]},
            "head_shadow": {"type": "boolean"}, "seed": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_spatialize,
    },
    "reverb": {
        "description": "Generate a shoebox-room impulse response (rir), convolve a clip with it (apply), or audit room acoustics.",
        "inputSchema": {"type": "object", "properties": {
            "operation": {"type": "string", "enum": ["rir", "apply", "audit"]},
            "src": {"type": "string"}, "out": {"type": "string"},
            "room": {"type": "string"}, "dims": {"type": "string"},
            "rt60": {"type": "number"}, "sr": {"type": "integer"},
            "max_order": {"type": "integer"}, "diffusion": {"type": "number"},
            "dry": {"type": "number"}, "wet": {"type": "number"},
            "seed": {"type": "integer"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_reverb,
    },
    "detect_onsets": {
        "description": "Detect transients/impacts by spectral flux; export timecodes, SRT, CSV or ready-to-render compose cues.",
        "inputSchema": {"type": "object", "required": ["src"], "properties": {
            "src": {"type": "string"}, "sensitivity": {"type": "number"},
            "min_gap_ms": {"type": "number"}, "srt": {"type": "string"},
            "csv": {"type": "string"}, "cues": {"type": "string"},
            "cue_source": {"type": "string"}, "cue_query": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_onsets,
    },
    "bwf_meta": {
        "description": "Read/write BWF bext broadcast metadata and an sfxp provenance chunk; audit a folder for delivery compliance.",
        "inputSchema": {"type": "object", "required": ["path"], "properties": {
            "operation": {"type": "string", "enum": ["show", "write", "audit"]},
            "path": {"type": "string"}, "out": {"type": "string"},
            "description": {"type": "string"}, "originator": {"type": "string"},
            "reference": {"type": "string"}, "license": {"type": "string"},
            "source": {"type": "string"}, "id": {"type": "string"},
            "date": {"type": "string"}, "time": {"type": "string"},
            "timeref": {"type": "integer"}, "strict": {"type": "boolean"}}},
        "handler": tool_bwf_meta,
    },
    "doctor": {
        "description": "Check runtime, ffmpeg, optional backends, library/bank integrity, scripts and MCP surface; reports repair commands.",
        "inputSchema": {"type": "object", "properties": {}},
        "handler": tool_doctor,
    },
    "granular": {
        "description": "Granular time stretch, pitch shift and texture clouds from one clip; deterministic with a seed.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "operation": {"type": "string", "enum": ["stretch", "pitch", "cloud"]},
            "src": {"type": "string"}, "out": {"type": "string"},
            "factor": {"type": "number"}, "semitones": {"type": "number"},
            "spread": {"type": "number"}, "duration": {"type": "number"},
            "grain_ms": {"type": "number"}, "hop_ms": {"type": "number"},
            "jitter_ms": {"type": "number"}, "seed": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_granular,
    },
    "audio_search": {
        "description": "Find sounds by acoustic similarity to a reference clip; ranks library/bank/folder files and explains the match.",
        "inputSchema": {"type": "object", "required": ["reference"], "properties": {
            "reference": {"type": "string"}, "dirs": {"type": "array",
                                                       "items": {"type": "string"}},
            "library": {"type": "string"}, "bank": {"type": "boolean"},
            "limit": {"type": "integer"}, "no_explain": {"type": "boolean"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_audio_search,
    },
    "soundscape": {
        "description": "Turn a scene description into layered stems plus a mixed, loudness-normalized WAV (dry-run returns the design).",
        "inputSchema": {"type": "object", "required": ["scene"], "properties": {
            "scene": {"type": "string"}, "out": {"type": "string"},
            "duration": {"type": "number"}, "lufs": {"type": "number"},
            "tp": {"type": "number"}, "dry_run": {"type": "boolean"},
            "no_stems": {"type": "boolean"}, "library": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_soundscape,
    },
    "platform_targets": {
        "description": "List/plan platform loudness targets (EBU, YouTube, Spotify, podcast, game) and normalize or audit a folder against one.",
        "inputSchema": {"type": "object", "properties": {
            "operation": {"type": "string", "enum": ["list", "plan", "normalize", "audit"]},
            "target": {"type": "string"}, "src": {"type": "string"},
            "out": {"type": "string"}, "dirs": {"type": "array",
                                                 "items": {"type": "string"}},
            "strict": {"type": "boolean"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_platform_targets,
    },
    "video_align": {
        "description": "Detect visual cuts/changes in a video and emit foley timecodes, cues or SRT.",
        "inputSchema": {"type": "object", "required": ["video"], "properties": {
            "video": {"type": "string"}, "fps": {"type": "number"},
            "sensitivity": {"type": "number"}, "min_gap_ms": {"type": "number"},
            "cues": {"type": "string"}, "cue_query": {"type": "string"},
            "srt": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_video_align,
    },
    "audio_repair": {
        "description": "Conservative repair: DC removal, short-clip declipping and steady-noise spectral subtraction.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "dc": {"type": "boolean"}, "declip": {"type": "boolean"},
            "denoise": {"type": "boolean"}, "noise_start_ms": {"type": "number"},
            "noise_end_ms": {"type": "number"}, "alpha": {"type": "number"},
            "sr": {"type": "integer"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_audio_repair,
    },
    "ducking": {
        "description": "Duck a background bed under speech/foreground using model-free VAD; returns ducked bed and mix.",
        "inputSchema": {"type": "object", "required": ["foreground", "background", "out_dir"],
                        "properties": {
            "foreground": {"type": "string"}, "background": {"type": "string"},
            "out_dir": {"type": "string"}, "depth": {"type": "number"},
            "threshold_db": {"type": "number"}, "sr": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_ducking,
    },
    "ambisonic": {
        "description": "Encode mono sources to Ambisonics FOA (SN3D/ACN) or 5.1/7.1 beds with vector panning and LFE feed.",
        "inputSchema": {"type": "object", "required": ["out"], "properties": {
            "src": {"type": "string"}, "sources": {"type": "string"},
            "out": {"type": "string"},
            "format": {"type": "string", "enum": ["foa", "51", "71"]},
            "azimuth": {"type": "number"}, "elevation": {"type": "number"},
            "distance": {"type": "number"}, "sr": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_ambisonic,
    },
    "bandwidth_extend": {
        "description": "Approximate bandwidth extension: harmonic color or deterministic spectral mirroring at doubled sample rate.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "mode": {"type": "string", "enum": ["harmonic", "spectral"]},
            "amount": {"type": "number"}, "drive": {"type": "number"},
            "seed": {"type": "integer"}, "sr": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_bandwidth_extend,
    },
    "blind_test": {
        "description": "Build a self-contained randomized A/B blind listening page with local vote export and a private identity key.",
        "inputSchema": {"type": "object", "required": ["a_dir", "b_dir", "out"],
                        "properties": {
            "a_dir": {"type": "string"}, "b_dir": {"type": "string"},
            "out": {"type": "string"}, "seed": {"type": "integer"},
            "question": {"type": "string"}}},
        "handler": tool_blind_test,
    },
    "i18n_intents": {
        "description": "Map Japanese/Korean/Spanish/French/German sound requests to canonical English intents without an API.",
        "inputSchema": {"type": "object", "properties": {
            "texts": {"type": "array", "items": {"type": "string"}},
            "batch": {"type": "string"}}},
        "handler": tool_i18n_intents,
    },
    "parallel_batch": {
        "description": "Resolve many intents in parallel processes with deterministic ordering and a manifest (no index write-back race).",
        "inputSchema": {"type": "object", "required": ["queries", "out_dir"], "properties": {
            "queries": {"type": "array", "items": {"type": "string"}},
            "out_dir": {"type": "string"}, "library": {"type": "string"},
            "workers": {"type": "integer"}, "commercial": {"type": "boolean"},
            "duration": {"type": "number"}, "no_bank": {"type": "boolean"},
            "provider": {"type": "string"}, "realistic": {"type": "boolean"}}},
        "handler": tool_parallel_batch,
    },
    "voice_to_sfx": {
        "description": "Turn a spoken-style requirement into provider audio via prompt rewriting; --realistic fails loudly without a configured connector.",
        "inputSchema": {"type": "object", "properties": {
            "texts": {"type": "array", "items": {"type": "string"}},
            "batch": {"type": "string"}, "out": {"type": "string"},
            "out_dir": {"type": "string"}, "duration": {"type": "number"},
            "commercial": {"type": "boolean"}, "realistic": {"type": "boolean"},
            "style": {"type": "string"}, "provider": {"type": "string"}}},
        "handler": tool_voice_to_sfx,
    },
    "game_events": {
        "description": "Validate a game-audio state graph and emit FMOD/Wwise event tables, states and CSV.",
        "inputSchema": {"type": "object", "properties": {
            "design": {}, "example": {"type": "boolean"},
            "validate_only": {"type": "boolean"}, "out": {"type": "string"}}},
        "handler": tool_game_events,
    },
    "sfx_cli": {
        "description": "Discover all tools or route a plain-language request to the right tool.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["list", "route"]}, "text": {"type": "string"}}},
        "handler": tool_sfx_cli,
    },
    "project_workspace": {
        "description": "Versioned .sfxproj workspace: init/add/status/verify/snapshot/diff/rollback/undo with transactional writes.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["init", "add", "status", "verify", "snapshot", "diff", "rollback", "undo"]},
            "root": {"type": "string"}, "name": {"type": "string"}, "id": {"type": "string"},
            "audio": {"type": "string"}, "seds": {"type": "string"}, "design": {"type": "string"},
            "source": {"type": "string"}, "license": {"type": "string"},
            "label": {"type": "string"}, "snapshot": {"type": "string"},
            "apply": {"type": "boolean"}}},
        "handler": tool_project_workspace,
    },
    "package_sign": {
        "description": "Sign a delivery pack with a sha256 manifest or verify it has not changed.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["sign", "verify"]}, "root": {"type": "string"},
            "out": {"type": "string"}, "manifest": {"type": "string"},
            "embed": {"type": "boolean"}, "note": {"type": "string"}}},
        "handler": tool_package_sign,
    },
    "diagnose": {
        "description": "Explain what is wrong with a clip and which tool fixes each finding.",
        "inputSchema": {"type": "object", "properties": {
            "src": {"type": "string"}, "target_lufs": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_diagnose,
    },
    "reaper_export": {
        "description": "Export a cue sheet to a Reaper .RPP project with tracks, items and markers.",
        "inputSchema": {"type": "object", "properties": {
            "design": {}, "out": {"type": "string"}, "copy_audio": {"type": "boolean"}}},
        "handler": tool_reaper_export,
    },
    "timeline_editor": {
        "description": "Generate an offline waveform timeline editor HTML that exports cues.json.",
        "inputSchema": {"type": "object", "properties": {
            "source": {"type": "string"}, "out": {"type": "string"}}},
        "handler": tool_timeline_editor,
    },
    "reference_match": {
        "description": "Coarse spectral-envelope and loudness match of a clip to a reference.",
        "inputSchema": {"type": "object", "properties": {
            "reference": {"type": "string"}, "target": {"type": "string"},
            "out": {"type": "string"}, "max_db": {"type": "number"},
            "loudness": {"type": "boolean"}}},
        "handler": tool_reference_match,
    },
    "import_library": {
        "description": "Scan an external audio folder, dedupe by hash and import into the library index; dry-run by default.",
        "inputSchema": {"type": "object", "properties": {
            "source": {"type": "string"}, "index": {"type": "string"},
            "license": {"type": "string"}, "source_name": {"type": "string"},
            "copy": {"type": "boolean"}, "apply": {"type": "boolean"}}},
        "handler": tool_import_library,
    },
    "provider_bridge": {
        "description": "List/check generation providers and route generation; realistic never falls back silently.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["list", "check", "generate"]}, "text": {"type": "string"},
            "out": {"type": "string"}, "realistic": {"type": "boolean"},
            "provider": {"type": "string"}, "duration": {"type": "number"},
            "commercial": {"type": "boolean"}, "style": {"type": "string"}}},
        "handler": tool_provider_bridge,
    },
    "benchmark_corpus": {
        "description": "Manage a licence-checked external evaluation corpus; downloads are explicit and hash-verified.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["init", "add-source", "download", "add-local", "build", "run", "status"]},
            "root": {"type": "string"}, "url": {"type": "string"},
            "license": {"type": "string"}, "sha256": {"type": "string"},
            "label": {"type": "string"}, "audio": {"type": "string"},
            "query": {"type": "string"}, "expected_id": {"type": "string"},
            "out": {"type": "string"}, "library": {"type": "string"}, "bank": {"type": "string"}}},
        "handler": tool_benchmark_corpus,
    },
    "foley_materials": {
        "description": "Parametric foley synthesis by surface, action, force, shoe and seed; deterministic sweeps.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["render", "sweep", "list"]}, "out": {"type": "string"},
            "out_dir": {"type": "string"}, "surface": {"type": "string"},
            "action": {"type": "string"}, "force": {"type": "number"},
            "shoe": {"type": "string"}, "seed": {"type": "integer"},
            "duration_ms": {"type": "integer"}, "axis": {"type": "string"},
            "values": {"type": "array"}}},
        "handler": tool_foley_materials,
    },
    "motion_path": {
        "description": "Animate a mono source on a flyby/orbit/linear/custom path with Doppler and binaural rendering.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "path": {"enum": ["flyby", "orbit", "linear", "custom"]},
            "duration": {"type": "number"}, "fps": {"type": "integer"},
            "room": {"type": "string"}, "seed": {"type": "integer"},
            "doppler": {"type": "number"}, "keys": {"type": ["object", "array", "string"]},
            "az_from": {"type": "number"}, "az_to": {"type": "number"},
            "dist_from": {"type": "number"}, "dist_to": {"type": "number"},
            "closest": {"type": "number"}, "elevation": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_motion_path,
    },
    "occlusion": {
        "description": "Time-varying occlusion filter: door/wall/head/curtain with smooth open/close transitions.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "preset": {"enum": ["door", "wall", "head", "curtain"]},
            "transition": {"enum": ["close", "open", "open_close", "closed"]},
            "ms": {"type": "number"}, "wet_room": {"type": "string"},
            "wet": {"type": "number"}, "seed": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_occlusion,
    },
    "reverb_zone": {
        "description": "Constant-power crossfade between two room impulse responses for game/VR zone transitions.",
        "inputSchema": {"type": "object", "required": ["src", "out"], "properties": {
            "src": {"type": "string"}, "out": {"type": "string"},
            "room_a": {"type": "string"}, "room_b": {"type": "string"},
            "cross_ms": {"type": "number"}, "wet": {"type": "number"},
            "seed": {"type": "integer"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_reverb_zone,
    },
    "beat_grid": {
        "description": "Detect BPM from audio or accept one; snap cue times to a beat grid and render a click track.",
        "inputSchema": {"type": "object", "properties": {
            "cues": {"type": ["string", "array"]}, "bpm": {"type": "number"},
            "detect_from": {"type": "string"}, "grid": {"enum": ["1/4", "1/8", "1/16"]},
            "offset_ms": {"type": "number"}, "out_cues": {"type": "string"},
            "click": {"type": "string"}, "duration_ms": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_beat_grid,
    },
    "midi_export": {
        "description": "Export cue timecodes to a Type-1 MIDI file with tempo map and optional per-id note mapping.",
        "inputSchema": {"type": "object", "required": ["out"], "properties": {
            "cues": {"type": ["string", "array"]}, "out": {"type": "string"},
            "bpm": {"type": "number"}, "ppq": {"type": "integer"},
            "note": {"type": "integer"}, "channel": {"type": "integer"},
            "velocity": {"type": "integer"}, "mapping": {"type": ["object", "string"]},
            "duration_ms": {"type": "number"}}},
        "handler": tool_midi_export,
    },
    "chain": {
        "description": "Validate and run a deterministic declarative DSP chain stored as .sfxchain JSON.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["describe", "validate", "run"]},
            "spec": {"type": ["object", "string"]}, "src": {"type": "string"},
            "out": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_chain,
    },
    "project_build": {
        "description": "Build a .sfxproj workspace into a hash-cached, signed delivery pack.",
        "inputSchema": {"type": "object", "required": ["root"], "properties": {
            "op": {"enum": ["build", "status"]}, "root": {"type": "string"},
            "out": {"type": "string"}, "target": {"type": "string"},
            "no_cache": {"type": "boolean"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_project_build,
    },
    "auto_organize": {
        "description": "Dry-run by default; classify audio by duration/centroid, dedupe by hash and optionally copy/move.",
        "inputSchema": {"type": "object", "required": ["source", "out"], "properties": {
            "source": {"type": "string"}, "out": {"type": "string"},
            "apply": {"type": "boolean"}, "mode": {"enum": ["copy", "move"]},
            "recursive": {"type": "boolean"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_auto_organize,
    },
    "cue_sheet": {
        "description": "Export cue timecodes to a production cue sheet CSV (and optional XML).",
        "inputSchema": {"type": "object", "required": ["out"], "properties": {
            "cues": {"type": ["string", "array"]}, "out": {"type": "string"},
            "xml": {"type": "string"}, "project": {"type": "string"},
            "license": {"type": "string"}, "source": {"type": "string"},
            "default_length_ms": {"type": "number"}}},
        "handler": tool_cue_sheet,
    },
    "release_gate": {
        "description": "Pre-delivery gate combining integrity, licence, loudness, pack QA and optional audible-fault diagnosis.",
        "inputSchema": {"type": "object", "required": ["root"], "properties": {
            "root": {"type": "string"}, "target": {"type": "string"},
            "deep": {"type": "boolean"}, "manifest": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_release_gate,
    },
    "ab_metrics": {
        "description": "Objective A/B comparison (A is reference) with deltas, similarity and concrete fix commands.",
        "inputSchema": {"type": "object", "required": ["a", "b"], "properties": {
            "a": {"type": "string"}, "b": {"type": "string"},
            "tol": {"type": "number"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_ab_metrics,
    },
    "library_browser": {
        "description": "Build an offline searchable audition HTML page over the library, procedural bank and optional folder.",
        "inputSchema": {"type": "object", "required": ["out"], "properties": {
            "library": {"type": "string"}, "bank": {"type": "string"},
            "extra_dir": {"type": "string"}, "out": {"type": "string"},
            "title": {"type": "string"}}},
        "handler": tool_library_browser,
    },
    "library_lint": {
        "description": "Read-only library consistency lint: missing or orphan files, duplicate audio, licences and path portability.",
        "inputSchema": {"type": "object", "required": ["library"], "properties": {
            "library": {"type": "string"}, "check_orphans": {"type": "boolean"}}},
        "handler": tool_library_lint,
    },
    "search_index": {
        "description": "Build, query or check a persistent acoustic fingerprint index for audio-query search.",
        "inputSchema": {"type": "object", "required": ["index"], "properties": {
            "op": {"type": "string", "enum": ["build", "query", "status"]},
            "index": {"type": "string"}, "library": {"type": "string"},
            "bank": {"type": "boolean"}, "dirs": {"type": "array", "items": {"type": "string"}},
            "reference": {"type": "string"}, "limit": {"type": "integer"},
            "explain": {"type": "boolean"}, "force": {"type": "boolean"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_search_index,
    },
    "script_to_foley": {
        "description": "Turn a script or scene description into a compose-ready foley cue design with a storyboard.",
        "inputSchema": {"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string"}, "pace_cjk": {"type": "number"},
            "pace_en": {"type": "number"}, "gap_ms": {"type": "integer"},
            "offset_ms": {"type": "integer"}, "length_ms": {"type": "integer"},
            "gain_db": {"type": "number"}, "source": {"type": "string"},
            "per_line": {"type": "integer"}, "validate": {"type": "boolean"}}},
        "handler": tool_script_to_foley,
    },
    "filename_normalize": {
        "description": "Plan or apply cross-platform filename normalisation with collision handling and a reversible map.",
        "inputSchema": {"type": "object", "required": ["source"], "properties": {
            "source": {"type": "string"}, "mode": {"type": "string"},
            "recursive": {"type": "boolean"}, "only_audio": {"type": "boolean"},
            "apply": {"type": "boolean"}, "copy": {"type": "boolean"},
            "destination": {"type": "string"}, "map_out": {"type": "string"}}},
        "handler": tool_filename_normalize,
    },
    "pack_delta": {
        "description": "Diff two delivery packs by content hash and optionally emit an incremental pack.",
        "inputSchema": {"type": "object", "required": ["old", "new"], "properties": {
            "old": {"type": "string"}, "new": {"type": "string"},
            "emit": {"type": "string"}, "manifest": {"type": "string"}}},
        "handler": tool_pack_delta,
    },
    "qa_report": {
        "description": "Convert a smoke log (or a fresh run) into a self-contained HTML QA report.",
        "inputSchema": {"type": "object", "required": ["out"], "properties": {
            "out": {"type": "string"}, "log": {"type": "string"},
            "log_text": {"type": "string"}, "run": {"type": "boolean"},
            "title": {"type": "string"}}},
        "handler": tool_qa_report,
    },
    "audio_watermark": {
        "description": "Embed or detect a deterministic reference-based fragile watermark with a sidecar key.",
        "inputSchema": {"type": "object", "required": [], "properties": {
            "op": {"type": "string", "enum": ["embed", "detect"]},
            "src": {"type": "string"}, "dst": {"type": "string"},
            "path": {"type": "string"}, "key": {"type": "string"},
            "seed": {"type": "integer"}, "strength": {"type": "number"},
            "bits": {"type": "integer"}, "threshold": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_audio_watermark,
    },
    "eq_designer": {
        "description": "Design RBJ biquad EQ with a response plot, or render it offline into audio.",
        "inputSchema": {"type": "object", "required": ["spec"], "properties": {
            "op": {"type": "string", "enum": ["design", "apply"]},
            "spec": {}, "src": {"type": "string"}, "dst": {"type": "string"},
            "sr": {"type": "integer"}, "svg": {"type": "string"},
            "csv": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_eq_designer,
    },
    "phase_align": {
        "description": "Estimate inter-track delay with GCC-PHAT and write aligned copies.",
        "inputSchema": {"type": "object", "required": ["reference", "targets"], "properties": {
            "reference": {"type": "string"}, "targets": {},
            "max_lag_ms": {"type": "number"}, "out_dir": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_phase_align,
    },
    "dynamic_range": {
        "description": "Deterministic compressor, gate, expander or limiter with a gain-reduction log.",
        "inputSchema": {"type": "object", "required": ["src", "dst"], "properties": {
            "src": {"type": "string"}, "dst": {"type": "string"},
            "mode": {"type": "string"}, "threshold_db": {"type": "number"},
            "ratio": {"type": "number"}, "knee_db": {"type": "number"},
            "attack_ms": {"type": "number"}, "release_ms": {"type": "number"},
            "makeup_db": {"type": "number"}, "log_csv": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_dynamic_range,
    },
    "ir_import": {
        "description": "Analyse and normalise an external impulse response, or convolve it with a source.",
        "inputSchema": {"type": "object", "required": ["src", "dst"], "properties": {
            "op": {"type": "string", "enum": ["normalise", "convolve"]},
            "src": {"type": "string"}, "dst": {"type": "string"},
            "ir": {"type": "string"}, "trim_silence": {"type": "boolean"},
            "remove_dc": {"type": "boolean"}, "peak_dbfs": {"type": "number"},
            "max_seconds": {"type": "number"}, "wet": {"type": "number"},
            "dry": {"type": "number"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_ir_import,
    },
    "audio_stats": {
        "description": "Batch acoustic statistics with distributions and z-score outliers.",
        "inputSchema": {"type": "object", "required": ["paths"], "properties": {
            "paths": {}, "z": {"type": "number"}, "csv": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_audio_stats,
    },
    "hrtf": {
        "description": "Binaural rendering with measured HRIR datasets (or analytic fallback): probe/demo/place/report.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["probe", "demo", "place", "report"]},
            "src": {"type": "string"}, "dst": {"type": "string"},
            "out": {"type": "string"}, "dir": {"type": "string"},
            "azimuth": {"type": "number"}, "elevation": {"type": "number"},
            "interpolate": {"type": "boolean"}, "room": {"type": "string"},
            "positions": {"type": "integer"}, "sr": {"type": "integer"},
            "seed": {"type": "integer"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_hrtf,
    },
    "robust_watermark": {
        "description": "Robust spread-spectrum watermark that survives re-encoding: embed/detect/sweep.",
        "inputSchema": {"type": "object", "required": ["hex"], "properties": {
            "op": {"enum": ["embed", "detect", "sweep"]},
            "hex": {"type": "string"}, "src": {"type": "string"},
            "dst": {"type": "string"}, "seed": {"type": "integer"},
            "strength": {"type": "number"}, "repeats": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_robust_watermark,
    },
    "ambience_long": {
        "description": "Long seamless procedural ambience beds (30s-minutes) with event density and loop seam.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["render", "report", "presets"]},
            "dst": {"type": "string"}, "preset": {"type": "string"},
            "duration": {"type": "number"}, "loop": {"type": "boolean"},
            "density": {"type": "number"}, "seed": {"type": "integer"},
            "lufs": {"type": "number"}, "sr": {"type": "integer"}}},
        "handler": tool_ambience_long,
    },
    "daw_export": {
        "description": "Export cues to FCP7 XML (Premiere/Resolve/FCP) or OMF-style CSV.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["export", "inspect"]},
            "cues": {}, "file": {"type": "string"}, "dst": {"type": "string"},
            "format": {"enum": ["fcp7", "omfcsv"]}, "name": {"type": "string"},
            "fps": {"type": "number"}, "audio_root": {"type": "string"},
            "copy_audio": {"type": "string"}}},
        "handler": tool_daw_export,
    },
    "contract_test": {
        "description": "Executable acceptance contracts for sound effects: run/auto/example with per-assertion evidence.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["run", "auto", "example"]}, "contract": {},
            "root": {"type": "string"}, "ffmpeg": {"type": "string"},
            "strict": {"type": "boolean"}}},
        "handler": tool_contract_test,
    },
    "audibility": {
        "description": "Perceptual masking analysis: will a sound be heard under dialogue/music/ambience?",
        "inputSchema": {"type": "object", "required": ["sfx"], "properties": {
            "op": {"enum": ["analyse", "bands"]}, "sfx": {"type": "string"},
            "masks": {}, "mask_type": {"enum": ["music", "speech", "noise"]},
            "mask_db": {"type": "number"}, "gain_db": {"type": "number"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_audibility,
    },
    "sfx_bom": {
        "description": "Audio supply-chain BOM: lineage, license impact analysis and drift verification.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["build", "query", "impact", "verify", "summary"]},
            "root": {"type": "string"}, "bom": {}, "sha": {"type": "string"},
            "file": {"type": "string"}, "license": {"type": "string"},
            "source": {"type": "string"}, "note": {"type": "string"}}},
        "handler": tool_sfx_bom,
    },
    "capsule": {
        "description": "Reproducibility capsule: freeze design+assets+scripts+versions, replay and verify sha.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["freeze", "inspect", "replay", "verify"]},
            "design": {"type": "string"}, "dst": {"type": "string"},
            "capsule": {"type": "string"}, "audio": {"type": "string"},
            "assets": {"type": "array"}, "scripts": {"type": "array"},
            "command": {"type": "string"}, "work": {"type": "string"},
            "note": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_capsule,
    },
    "semantic_diff": {
        "description": "Human-readable diff of two sounds or packs: brighter/longer/louder/moved, with thresholds.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["files", "pack"]}, "old": {"type": "string"},
            "new": {"type": "string"}, "old_dir": {"type": "string"},
            "new_dir": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_semantic_diff,
    },
    "coverage_planner": {
        "description": "Plan sound coverage from a product event/UI list: what exists, what is missing, SEDS drafts.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["plan", "table", "example"]}, "items": {},
            "library": {"type": "string"}, "bank": {"type": "string"},
            "plan": {"type": "string"}, "dst": {"type": "string"},
            "seds_out": {"type": "string"}, "min_score": {"type": "number"}}},
        "handler": tool_coverage_planner,
    },
    "fault_injection": {
        "description": "Chaos test a sound: transcode/low-pass/bit-crush/gain/trim mutations re-run an acceptance contract and report the failure boundary.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["sweep", "apply", "mutations"]},
            "src": {"type": "string"}, "dst": {"type": "string"},
            "contract": {}, "out": {"type": "string"},
            "mutation": {"type": "string"},
            "mutations": {"type": "array"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_fault_injection,
    },
    "accessibility": {
        "description": "Hearing-loss accessibility audit: information retention, confusable pairs and attenuated simulation under simulated audiograms.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["audit", "matrix", "simulate", "profiles"]},
            "files": {}, "src": {"type": "string"}, "dst": {"type": "string"},
            "profile": {"enum": ["normal", "presbycusis_mild", "presbycusis_moderate", "noise_induced", "low_freq_loss", "single_ear_right"]},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_accessibility,
    },
    "collision_analysis": {
        "description": "Predict co-trigger collisions in a game event table: clipping, Bark masking, voice and priority budget risks.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["analyse", "example", "table"]},
            "doc": {}, "report": {"type": "string"}, "dst": {"type": "string"},
            "root": {"type": "string"}, "voice_budget": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_collision_analysis,
    },
    "sonic_map": {
        "description": "2D perceptual map of a sound library with crowded cells and empty design regions translated into target descriptors.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["map", "gaps", "svg"]},
            "files": {"type": "array"}, "grid": {"type": "integer"},
            "top": {"type": "integer"}, "svg": {"type": "string"},
            "report": {"type": "string"}, "dst": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_sonic_map,
    },
    "size_optimizer": {
        "description": "Minimise pack byte size under loudness and spectral-drift constraints by searching codec/bitrate/sample-rate candidates.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["optimise", "candidates", "report"]},
            "files": {"type": "array"}, "dirs": {"type": "array"},
            "out": {"type": "string"}, "target_lufs": {"type": "number"},
            "max_dist": {"type": "number"}, "max_candidates": {"type": "integer"},
            "result": {"type": "string"}, "top": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_size_optimizer,
    },
    "discriminability": {
        "description": "Find separate cues that sound too similar: Bark-band + envelope + duration distance with confusion verdict and advice.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["files", "pack", "matrix"]},
            "a": {"type": "string"}, "b": {"type": "string"},
            "files": {"type": "array"}, "dst": {"type": "string"},
            "top": {"type": "integer"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_discriminability,
    },
    "spectrum_allocator": {
        "description": "Greedy priority-based frequency slot plan for co-triggered cues, with target bands and shift suggestions.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["allocate", "example", "report"]},
            "doc": {}, "plan": {"type": "string"}, "dst": {"type": "string"},
            "out": {"type": "string"}}},
        "handler": tool_spectrum_allocator,
    },
    "spatial_verify": {
        "description": "Measure actual azimuth of a binaural render via GCC-PHAT ITD and verify against a target.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["verify", "measure", "sweep"]},
            "file": {"type": "string"}, "mono": {"type": "string"},
            "target": {"type": "number"}, "tolerance": {"type": "number"},
            "angles": {"type": "array"}, "out": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_spatial_verify,
    },
    "memory_budget": {
        "description": "Runtime PCM memory estimate for a game event table with bus breakdown and savings advice.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["analyse", "example", "table"]},
            "doc": {}, "root": {"type": "string"},
            "budget_kb": {"type": "number"}, "report": {"type": "string"},
            "dst": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_memory_budget,
    },
    "device_response": {
        "description": "Simulate phone/laptop/TV/headphone responses and report which bands survive on each device.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["audit", "simulate", "devices"]},
            "files": {}, "src": {"type": "string"}, "dst": {"type": "string"},
            "device": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_device_response,
    },
    "describe_sfx": {
        "description": "Reverse-engineer a clip into plain-language descriptors and a SEDS draft.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["describe", "seds", "batch"]},
            "file": {"type": "string"}, "files": {"type": "array"},
            "name": {"type": "string"}, "out": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_describe_sfx,
    },
    "gain_staging": {
        "description": "Plan relative LUFS per game event by priority and flag loudness inversions on a bus.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["plan", "example", "table"]},
            "doc": {}, "root": {"type": "string"},
            "floor": {"type": "number"}, "ceiling": {"type": "number"},
            "report": {"type": "string"}, "dst": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_gain_staging,
    },
    "scorecard": {
        "description": "Composite 0-100 pack health score across integrity, loudness, variety, accessibility and efficiency.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["score", "radar"]},
            "files": {"type": "array"}, "limit": {"type": "integer"},
            "report": {"type": "string"}, "dst": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_scorecard,
    },
    "artifact_detector": {
        "description": "Detect clipping, DC, truncated HF, spectral holes, over-quantisation and phase cancellation.",
        "inputSchema": {"type": "object", "properties": {
            "file": {"type": "string"}, "dir": {"type": "string"},
            "limit": {"type": "integer"}, "out": {"type": "string"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_artifact_detector,
    },
    "changelog": {
        "description": "Write a Markdown release changelog from a semantic diff or two pack directories.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["write", "from-dirs"]},
            "diff": {"type": "string"}, "old": {"type": "string"},
            "new": {"type": "string"}, "dst": {"type": "string"},
            "title": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_changelog,
    },
    "variation_audit": {
        "description": "Audit generated variations: too similar to help, or too different to share an identity.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["audit", "table"]},
            "files": {"type": "array"}, "report": {"type": "string"},
            "dst": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_variation_audit,
    },
    "voice_scheduler": {
        "description": "Simulate runtime voice allocation: who gets stolen/dropped when events exceed the voice cap.",
        "inputSchema": {"type": "object", "properties": {
            "events": {"type": "array"}, "voices": {"type": "integer"},
            "policy": {"enum": ["priority", "fifo", "lifo", "group"]},
            "steal": {"type": "boolean"}, "age_bias": {"type": "number"},
            "max_per_group": {"type": "integer"}}},
        "handler": tool_voice_scheduler,
    },
    "transient_fidelity": {
        "description": "Check whether a lossy encode dulled the attack of a transient cue.",
        "inputSchema": {"type": "object", "properties": {
            "original": {"type": "string"}, "encoded": {"type": "string"},
            "ffmpeg": {"type": "string"}, "sr": {"type": "integer"},
            "window_ms": {"type": "number"}, "tol": {"type": "number"}}},
        "handler": tool_transient_fidelity,
    },
    "headroom_planner": {
        "description": "Plan bus headroom for simultaneously triggered cues and recommend trim.",
        "inputSchema": {"type": "object", "properties": {
            "cues": {"type": "array"}, "ceiling": {"type": "number"},
            "headroom": {"type": "number"}, "max_gain": {"type": "number"}}},
        "handler": tool_headroom_planner,
    },
    "caption_timing": {
        "description": "Turn sound-event cues into timed SRT/VTT/JSON captions with direction labels.",
        "inputSchema": {"type": "object", "properties": {
            "cues": {"type": "array"}, "min_importance": {"type": "number"},
            "min_duration_ms": {"type": "number"}, "style": {"type": "string"},
            "format": {"enum": ["srt", "vtt", "json"]}}},
        "handler": tool_caption_timing,
    },
    "pan_law": {
        "description": "Report or render pan-law levels (constant power vs linear) to prevent 3 dB centre jumps.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["report", "render"]}, "law": {"type": "string"},
            "dst": {"type": "string"}, "sr": {"type": "integer"},
            "seconds": {"type": "number"}}},
        "handler": tool_pan_law,
    },
    "loudness_drift": {
        "description": "Detect loudness creep between two revisions of a sound pack.",
        "inputSchema": {"type": "object", "properties": {
            "old_dir": {"type": "string"}, "new_dir": {"type": "string"},
            "ffmpeg": {"type": "string"}, "threshold": {"type": "number"}}},
        "handler": tool_loudness_drift,
    },
    "room_from_reference": {
        "description": "Estimate a room (T20/T30) from a reference recording and render a matching cue.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["match", "measure"]},
            "reference": {"type": "string"}, "cue": {"type": "string"},
            "dst": {"type": "string"}, "ffmpeg": {"type": "string"},
            "sr": {"type": "integer"}, "wet": {"type": "number"},
            "seed": {"type": "integer"}}},
        "handler": tool_room_from_reference,
    },
    "sample_accuracy": {
        "description": "Predict how a cue survives lower sample rates / bit depths on mobile devices.",
        "inputSchema": {"type": "object", "properties": {
            "file": {"type": "string"}, "rates": {"type": "array"},
            "bits": {"type": "integer"}, "sr": {"type": "integer"},
            "ffmpeg": {"type": "string"}}},
        "handler": tool_sample_accuracy,
    },
    "phase_coherence": {
        "description": "Check L/R polarity, mono fold-down loss and stereo width of a cue.",
        "inputSchema": {"type": "object", "properties": {
            "file": {"type": "string"}, "ffmpeg": {"type": "string"},
            "sr": {"type": "integer"}}},
        "handler": tool_phase_coherence,
    },
    "bark_mask_budget": {
        "description": "Spend Bark critical-band attention budget and find cues masked by others.",
        "inputSchema": {"type": "object", "properties": {
            "cues": {"type": "array"}, "threshold": {"type": "number"}}},
        "handler": tool_bark_mask_budget,
    },
    "trigger_rate_limit": {
        "description": "Find cues triggered faster than they can be heard and propose cooldown limits.",
        "inputSchema": {"type": "object", "properties": {
            "events": {"type": "array"}, "default_gap": {"type": "number"},
            "custom": {"type": "object"}}},
        "handler": tool_trigger_rate_limit,
    },
    "exposure_dose": {
        "description": "Estimate NIOSH-style listening-exposure dose of a pack or play session.",
        "inputSchema": {"type": "object", "properties": {
            "events": {"type": "array"}, "level_db": {"type": "number"},
            "hours": {"type": "number"}, "pack": {"type": "boolean"},
            "reference": {"type": "number"}, "exchange": {"type": "number"}}},
        "handler": tool_exposure_dose,
    },
    "quality_badge": {
        "description": "Render a self-contained SVG quality badge (score/drift/masking/licence).",
        "inputSchema": {"type": "object", "properties": {
            "score": {"type": "number"}, "lufs_drift": {"type": "number"},
            "masking": {"type": "integer"}, "license_pass": {"type": "integer"},
            "license_total": {"type": "integer"}, "title": {"type": "string"}}},
        "handler": tool_quality_badge,
    },
    "retrieval_confidence": {
        "description": "Score retrieval trust: confidence, top1/top2 margin, agreement, decision path and semantic cache.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["assess", "cache"]}, "query": {"type": "string"},
            "candidates": {"type": "array"}, "threshold": {"type": "number"},
            "commercial": {"type": "boolean"}, "get": {"type": "boolean"},
            "dir": {"type": "string"}, "value": {}, "path": {"type": "string"}}},
        "handler": tool_retrieval_confidence,
    },
    "index_maintenance": {
        "description": "Detect orphan/stale/missing acoustic-index entries and emit a prune/patch plan.",
        "inputSchema": {"type": "object", "required": ["index"], "properties": {
            "op": {"enum": ["audit", "plan"]}, "index": {"type": "string"},
            "dirs": {"type": "array"}, "verify_hash": {"type": "boolean"}}},
        "handler": tool_index_maintenance,
    },
    "ambiguity": {
        "description": "Score how clear a natural-language sound intent is; returns targeted clarifying questions.",
        "inputSchema": {"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string"}}},
        "handler": tool_ambiguity,
    },
    "synthesizability": {
        "description": "Grade a SEDS design as BLOCKED/APPROXIMATION/ACCEPTABLE before spending render time.",
        "inputSchema": {"type": "object", "properties": {
            "doc": {"type": "object"}, "path": {"type": "string"},
            "strict": {"type": "boolean"}}},
        "handler": tool_synthesizability,
    },
    "variation_constraints": {
        "description": "Check generated variations are perceptually useful (not too close, not too far).",
        "inputSchema": {"type": "object", "properties": {
            "ffmpeg": {"type": "string"}, "files": {"type": "array"},
            "lower": {"type": "number"}, "upper": {"type": "number"}}},
        "handler": tool_variation_constraints,
    },
    "layer_alignment": {
        "description": "Measure layer phase delay/polarity and return per-layer delay/gain compensation advice.",
        "inputSchema": {"type": "object", "properties": {
            "ffmpeg": {"type": "string"}, "files": {"type": "array"},
            "reference": {"type": "string"}}},
        "handler": tool_layer_alignment,
    },
    "spatial_ci": {
        "description": "Confidence intervals over repeated azimuth checks plus multi-distance cue stability.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["sweep", "distance"]}, "ffmpeg": {"type": "string"},
            "file": {"type": "string"}, "src": {"type": "string"},
            "azimuths": {"type": "array"}, "azimuth": {"type": "number"},
            "distances": {"type": "array"}, "repeats": {"type": "integer"}}},
        "handler": tool_spatial_ci,
    },
    "reverb_calibration": {
        "description": "Measure a shoebox IR by Schroeder integration and suggest the RT60 input that hits the target.",
        "inputSchema": {"type": "object", "properties": {
            "rt60": {"type": "number"}, "dims": {"type": "array"},
            "sr": {"type": "integer"}, "seed": {"type": "integer"}}},
        "handler": tool_reverb_calibration,
    },
    "gate_profiles": {
        "description": "Versioned gate profiles (internal/platform/broadcast) for release thresholds.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["check", "list"]}, "report": {"type": "object"},
            "profile": {"enum": ["internal", "platform", "broadcast"]}}},
        "handler": tool_gate_profiles,
    },
    "watermark_fec": {
        "description": "Repetition-code payload FEC for the 24-bit watermark plus real ffmpeg attack sweep.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["encode", "decode", "sweep"]}, "hex": {"type": "string"},
            "coded": {"type": "string"}, "repeat": {"type": "integer"},
            "file": {"type": "string"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_watermark_fec,
    },
    "ab_confidence": {
        "description": "Bootstrap CI and sign test for A/B metrics; marks significant vs inconclusive.",
        "inputSchema": {"type": "object", "properties": {
            "a": {"type": "object"}, "b": {"type": "object"},
            "key": {"type": "string"}, "seed": {"type": "integer"},
            "practical": {"type": "number"}}},
        "handler": tool_ab_confidence,
    },
    "benchmark_strata": {
        "description": "Stratified MRR by intent category to surface the weak slice hidden by aggregate MRR.",
        "inputSchema": {"type": "object", "properties": {
            "golden": {"type": "object"}, "min_cases": {"type": "integer"}}},
        "handler": tool_benchmark_strata,
    },
    "score_explain": {
        "description": "Recompute pack score with configurable weights and explain each axis deduction.",
        "inputSchema": {"type": "object", "properties": {
            "axes": {"type": "object"}, "weights": {"type": "object"}}},
        "handler": tool_score_explain,
    },
    "artifact_calibration": {
        "description": "Measure artifact detector true/false positive rates on a synthetic labelled control set.",
        "inputSchema": {"type": "object", "properties": {
            "threshold": {"type": "number"}, "ffmpeg": {"type": "string"}}},
        "handler": tool_artifact_calibration,
    },
    "measured_data": {
        "description": "Import validated real HRIR/device/audiogram measurements; unimported kinds stay ADVISORY.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"enum": ["import", "status"]},
            "kind": {"enum": ["hrir", "device", "audiogram"]},
            "src": {"type": "string"}, "base": {"type": "string"}}},
        "handler": tool_measured_data,
    },
    "open_console": {
        "description": "Open or focus the standalone desktop console window (the human-facing UI). "
                       "Reuses the running window and switches to the requested tab/selection.",
        "inputSchema": {"type": "object", "properties": {
            "op": {"type": "string", "enum": ["open", "status", "close"],
                   "description": "open (default), status, or close"},
            "tab": {"type": "string", "enum": ["overview", "library", "specs", "system"]},
            "select": {"type": "string",
                       "description": "sound id or audio file path to preselect"},
            "wait": {"type": "boolean",
                     "description": "wait until the window signals ready (default true)"}}},
        "handler": tool_open_console,
    },
}


# ---------------------------------------------------------------------------
# JSON-RPC dispatcher
# ---------------------------------------------------------------------------

def dispatch(msg):
    """Return a JSON-RPC response dict, or None for notifications."""
    if not isinstance(msg, dict) or "jsonrpc" not in msg:
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "invalid request"}}
    rid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "sound-effect-resolver", "version": "1.0.0"},
        }}
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "tools": [{"name": n, "description": t["description"],
                       "inputSchema": t["inputSchema"]} for n, t in TOOLS.items()]}}
    if method == "tools/call":
        name = params.get("name")
        tool = TOOLS.get(name)
        if not tool:
            return {"jsonrpc": "2.0", "id": rid,
                    "error": {"code": -32601, "message": "unknown tool: %s" % name}}
        # All skill code prints JSON to stdout; capture it so stdio stays clean.
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                result = tool["handler"](params.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": _text(result)}], "isError": False}}
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": _text({"error": str(e)})}]},
                "isError": True}
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": -32601, "message": "unknown method: %s" % method}}


def serve_stdio():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as e:
            print(_text({"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32700, "message": str(e)}}), flush=True)
            continue
        resp = dispatch(msg)
        if resp is not None:
            print(json.dumps(resp, ensure_ascii=False), flush=True)


def serve_http(host, port, token=None):
    class Handler(BaseHTTPRequestHandler):
        def _authorised(self):
            if not token:
                return True
            return self.headers.get("X-WorkBuddy-Token") == token

        def do_GET(self):
            if self.path.rstrip("/") == "/health":
                body = json.dumps({"status": "ok", "tools": list(TOOLS),
                                   "auth_required": bool(token)}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_error(404)

        def do_POST(self):
            if not self._authorised():
                self.send_error(401, "local token required")
                return
            n = int(self.headers.get("Content-Length", 0))
            try:
                msg = json.loads(self.rfile.read(n).decode("utf-8"))
                resp = dispatch(msg)
            except Exception as e:
                resp = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": str(e)}}
            body = json.dumps(resp or {}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            print("HTTP " + (fmt % args), file=sys.stderr)

    srv = ThreadingHTTPServer((host, port), Handler)
    print("listening on http://%s:%d" % (host, port), file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="MCP stdio / loopback HTTP JSON-RPC server.")
    ap.add_argument("--http", default=None, metavar="HOST:PORT",
                    help="Serve JSON-RPC over loopback HTTP instead of stdio")
    ap.add_argument("--token", default=None,
                    help="Require X-WorkBuddy-Token header on HTTP POST (recommended)")
    args = ap.parse_args(argv)
    if args.http:
        host, _, port = args.http.rpartition(":")
        host = host or "127.0.0.1"
        if host not in ("127.0.0.1", "localhost", "::1"):
            print("refusing to bind non-loopback host %r" % host, file=sys.stderr)
            return 2
        serve_http(host, int(port or 8765), args.token)
    else:
        serve_stdio()
    return 0


if __name__ == "__main__":
    sys.exit(main())
