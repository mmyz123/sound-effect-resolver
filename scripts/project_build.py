"""Build a .sfxproj workspace into a signed delivery pack with hash caching.

Standard CLI: project_build.py build WORKSPACE --out PACKDIR [--target youtube]
              [--no-cache] [--ffmpeg ffmpeg] | status WORKSPACE
Output: JSON on stdout. Every build is reproducible from the workspace manifest.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import project_workspace as PW  # noqa: E402
import package_sign as PS  # noqa: E402
import platform_targets as PT  # noqa: E402
import compose as CO  # noqa: E402


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _source(root, entry):
    for key in ("audio", "design", "seds"):
        rel = entry.get(key)
        if not rel:
            continue
        p = os.path.normpath(os.path.join(root, rel))
        if os.path.isfile(p):
            return key, p
    return None, None


def build(root, out_dir, target=None, cache=True, ffmpeg="ffmpeg"):
    doc = PW._load(root)
    os.makedirs(out_dir, exist_ok=True)
    cache_path = os.path.join(out_dir, ".build-cache.json")
    state = {}
    if cache and os.path.isfile(cache_path):
        try:
            state = json.load(open(cache_path, encoding="utf-8"))
        except (ValueError, OSError):
            state = {}
    rows = []
    counts = {"built": 0, "skipped": 0, "failed": 0}
    for entry in sorted(doc.get("entries", []), key=lambda e: e["id"]):
        eid = entry["id"]
        kind, src = _source(os.path.abspath(root), entry)
        row = {"id": eid, "kind": kind}
        if not src:
            row.update(status="FAILED", reason="NO_SOURCE")
            counts["failed"] += 1
            rows.append(row)
            continue
        digest = _sha(src)
        dest = os.path.join(out_dir, eid + ".wav")
        if (cache and state.get(eid, {}).get("sha") == digest
                and state.get(eid, {}).get("target") == (target or "")
                and os.path.isfile(dest)):
            row.update(status="SKIPPED", file=os.path.basename(dest),
                       sha256=digest)
            counts["skipped"] += 1
            rows.append(row)
            continue
        try:
            tmp = os.path.join(out_dir, "." + eid + ".render.wav")
            if kind == "audio":
                shutil.copyfile(src, tmp)
            else:
                design = json.load(open(src, encoding="utf-8"))
                CO.compose(design, tmp, {}, ffmpeg=ffmpeg)
            if target:
                normalised = os.path.join(out_dir, "." + eid + ".norm.wav")
                PT.normalize(ffmpeg, tmp, normalised, target)
                os.replace(normalised, tmp)
            os.replace(tmp, dest)
            state[eid] = {"sha": digest, "target": target or "",
                          "output_sha256": _sha(dest)}
            row.update(status="BUILT", file=os.path.basename(dest),
                       sha256=digest, output_sha256=state[eid]["output_sha256"])
            counts["built"] += 1
        except Exception as e:  # noqa: BLE001
            for p in (os.path.join(out_dir, "." + eid + ".render.wav"),
                      os.path.join(out_dir, "." + eid + ".norm.wav")):
                if os.path.isfile(p):
                    os.remove(p)
            row.update(status="FAILED", reason=str(e)[:200])
            counts["failed"] += 1
        rows.append(row)
    if cache:
        with open(cache_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2, sort_keys=True)
    build_doc = {"schema": "sfx.build.v1", "workspace": os.path.abspath(root),
                 "workspace_name": doc.get("name"), "target": target,
                 "counts": counts, "entries": rows}
    with open(os.path.join(out_dir, "build.json"), "w", encoding="utf-8") as fh:
        json.dump(build_doc, fh, ensure_ascii=False, indent=2, sort_keys=True)
    signed = PS.sign(out_dir, note="workspace build " + os.path.abspath(root))
    verified = PS.verify(out_dir)
    return {"ok": counts["failed"] == 0 and verified["ok"],
            "counts": counts, "entries": rows, "signed": signed,
            "verified": {"verdict": verified["verdict"],
                         "missing": verified["missing"],
                         "extra": verified["extra"],
                         "changed": verified["changed"]}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    bp = sub.add_parser("build")
    bp.add_argument("root")
    bp.add_argument("--out", required=True)
    bp.add_argument("--target", choices=sorted(PT.TARGETS))
    bp.add_argument("--no-cache", action="store_true")
    bp.add_argument("--ffmpeg", default="ffmpeg")
    sp = sub.add_parser("status")
    sp.add_argument("root")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(PW.status(a.root), ensure_ascii=False))
        return 0
    rep = build(a.root, a.out, a.target, not a.no_cache, a.ffmpeg)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
