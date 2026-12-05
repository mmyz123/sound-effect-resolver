#!/usr/bin/env python3
"""Single control surface for every audio generation provider.

Lists backends, reports which are actually configured, validates a commercial
request against provider licences, and routes generation. Realistic requests
fail loudly when no connector is configured: they never fall back to a sine
sweep or other synthetic stand-in.
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import generate as G  # noqa: E402
import i18n_intents as I18N  # noqa: E402

CANDIDATES = ["elevenlabs", "stability", "sonilo", "http", "mglc", "connector",
              "cli", "offline", "local"]
REALISTIC = {"elevenlabs", "stability", "sonilo", "http", "mglc", "connector", "cli"}
ENV_HINT = {
    "elevenlabs": "ELEVENLABS_API_KEY", "stability": "STABILITY_API_KEY",
    "sonilo": "SONILO_API_KEY", "http": "SFX_HTTP_URL",
    "mglc": "MGLC_CMD", "connector": "CONNECTOR_CMD", "cli": "CONNECTOR_CMD",
    "offline": "always available (non-commercial synth)", "local": "optional local model",
}


def catalog(commercial=False):
    chosen, env = G.available_realistic_provider()
    rows = []
    for name in CANDIDATES:
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                p = G.get_provider(name, commercial=commercial)
            pname = getattr(p, "name", name)
            lic = getattr(p, "license", "unknown")
            status = "configured" if (name == chosen or name == "offline") else "unconfigured"
            rows.append({"key": name, "name": pname, "license": lic,
                         "commercial_ok": lic in ("commercial_safe", "royalty_free"),
                         "realistic_capable": name in REALISTIC,
                         "status": status, "configure_with": ENV_HINT.get(name, "")})
        except Exception as e:
            rows.append({"key": name, "status": "unavailable", "error": str(e)[:120],
                         "configure_with": ENV_HINT.get(name, "")})
    return {"ok": True, "selected_realistic": chosen, "configured_by": env,
            "providers": rows,
            "note": "realistic backend is never silently substituted with offline synthesis"}


def check():
    c = catalog()
    failures = [r for r in c["providers"] if r["status"] == "unavailable"]
    return {"ok": not failures, "configured_realistic": c["selected_realistic"],
            "usable_count": sum(1 for r in c["providers"] if r["status"] in ("configured", "unconfigured")),
            "failures": failures, "catalog": c}


def generate(text, out, realistic=False, provider_name="auto", duration=5.0,
             commercial=False, style=None, samples=1):
    canonical = I18N.map_query(text, include_original=True)
    core = canonical.get("expanded") or text
    prompt_parts = ["sound effect", core]
    if style:
        prompt_parts.append(style)
    prompt = ", ".join(prompt_parts)
    chosen, env = G.available_realistic_provider()
    if realistic and chosen is None:
        return {"ok": False, "error": "REALISTIC_PROVIDER_NOT_CONFIGURED",
                "input": text, "prompt": prompt,
                "configure_with": ["ELEVENLABS_API_KEY", "STABILITY_API_KEY",
                                   "SONILO_API_KEY", "SFX_HTTP_URL", "CONNECTOR_CMD"],
                "hint": "no connector: use the procedural bank instead, with no substitution"}
    name = chosen if (realistic and provider_name == "auto") else provider_name
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            p = G.get_provider(name, commercial=commercial, realistic=realistic)
    except Exception as e:
        return {"ok": False, "error": "PROVIDER_UNAVAILABLE", "provider": name, "detail": str(e)}
    if commercial and getattr(p, "license", "unknown") == "non_commercial":
        return {"ok": False, "error": "LICENSE_BLOCKS_COMMERCIAL", "provider": name,
                "license": getattr(p, "license")}
    try:
        paths = p.generate(prompt, duration=duration, samples=samples)
    except Exception as e:
        return {"ok": False, "error": "GENERATION_FAILED", "provider": name, "detail": str(e)}
    if not paths or not os.path.exists(paths[0]):
        return {"ok": False, "error": "PROVIDER_RETURNED_NO_FILE", "provider": name}
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    if os.path.abspath(paths[0]) != os.path.abspath(out):
        shutil.copyfile(paths[0], out)
    return {"ok": True, "provider": getattr(p, "name", name), "realistic": realistic,
            "input": text, "prompt": prompt, "output": os.path.abspath(out),
            "license": getattr(p, "license", "unknown"),
            "language": canonical.get("detected_language"),
            "note": "audition and run QA before delivery"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list"); p.add_argument("--commercial", action="store_true")
    sub.add_parser("check")
    p = sub.add_parser("generate"); p.add_argument("text"); p.add_argument("--out", required=True)
    p.add_argument("--realistic", action="store_true"); p.add_argument("--provider", default="auto")
    p.add_argument("--duration", type=float, default=5.0)
    p.add_argument("--commercial", action="store_true"); p.add_argument("--style")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        r = catalog(a.commercial)
    elif a.cmd == "check":
        r = check()
    else:
        r = generate(a.text, a.out, a.realistic, a.provider, a.duration, a.commercial, a.style)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
