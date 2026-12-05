#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bill of Materials for sound deliveries (audio supply-chain provenance).

Software has SBOM;音效交付没有。This builds a queryable lineage graph over
every clip in a delivery root: source asset, license, processing chain, seed,
tool versions, sha256 and signature. It composes data already emitted by
bwf_meta / package_sign / audio_watermark / project_workspace into one layer.

Commands:
  build    ROOT --out bom.json [--note TEXT]
  query    bom.json --sha PREFIX [--file NAME] [--license LIC]
  impact   bom.json --source SRC       # what breaks if this source is revoked
  verify   bom.json --root DIR         # re-hash every asset, report drift
  summary  bom.json
"""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aac")
SKIP = {"__pycache__", ".git", ".sfxproj.history", "_work"}


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _tool_versions():
    import platform
    out = {"python": platform.python_version()}
    for mod in ("numpy",):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, "__version__", "unknown")
        except Exception:  # noqa: BLE001
            out[mod] = "absent"
    try:
        import subprocess
        p = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True)
        out["ffmpeg"] = p.stdout.splitlines()[0] if p.stdout else "unknown"
    except Exception:  # noqa: BLE001
        out["ffmpeg"] = "absent"
    return out


def _read_meta(path):
    """Best-effort provenance from a sidecar .json or manifest."""
    for cand in (path + ".json", os.path.splitext(path)[0] + ".wmkey",
                 os.path.splitext(path)[0] + ".meta.json"):
        if os.path.isfile(cand):
            try:
                return cand, json.load(open(cand, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                return cand, None
    return None, None


def build(root, note=""):
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        return {"ok": False, "error": "NOT_A_DIRECTORY", "root": root}
    components = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for fn in sorted(names):
            full = os.path.join(base, fn)
            if fn.lower().endswith(AUDIO_EXT):
                sidecar, meta = _read_meta(full)
                src = (meta or {}).get("source") or (meta or {}).get("source_name")
                lic = (meta or {}).get("license") or (meta or {}).get("licence") or "unknown"
                components.append({
                    "id": hashlib.sha256(full.encode("utf-8")).hexdigest()[:12],
                    "path": os.path.relpath(full, root).replace("\\", "/"),
                    "sha256": _sha(full),
                    "bytes": os.path.getsize(full),
                    "source": src or "local",
                    "license": lic,
                    "seed": (meta or {}).get("seed"),
                    "processing": (meta or {}).get("processing") or
                                  (meta or {}).get("chain") or [],
                    "sidecar": os.path.relpath(sidecar, root).replace("\\", "/")
                               if sidecar else None,
                    "watermark": "robust" if fn.endswith(".wm.wav") else
                                 ("fragile" if sidecar and "wmkey" in sidecar else "none"),
                })
    # Link processing chain names to other component ids where resolvable.
    by_name = {os.path.basename(c["path"]): c["id"] for c in components}
    for c in components:
        c["depends_on"] = [by_name[p] for p in c["processing"]
                           if isinstance(p, str) and p in by_name]

    doc = {"ok": True, "bom_version": 1, "root": root, "note": note,
           "tools": _tool_versions(), "components": components,
           "count": len(components),
           "license_summary": _license_summary(components),
           "sha256": hashlib.sha256(json.dumps(
               [c["sha256"] for c in components], sort_keys=True).encode()).hexdigest()[:16]}
    return doc


def _license_summary(components):
    out = {}
    for c in components:
        out[c["license"]] = out.get(c["license"], 0) + 1
    return dict(sorted(out.items()))


def query(doc, sha=None, file=None, license_name=None):
    rows = doc.get("components", [])
    out = []
    for c in rows:
        if sha and not c["sha256"].startswith(sha):
            continue
        if file and file.lower() not in c["path"].lower():
            continue
        if license_name and c["license"] != license_name:
            continue
        out.append(c)
    return {"ok": True, "matches": len(out), "components": out}


def impact(doc, source):
    rows = doc.get("components", [])
    direct = [c for c in rows if c["source"] == source or
              (isinstance(c["source"], str) and source.lower() in c["source"].lower())]
    ids = {c["id"] for c in direct}
    indirect = [c for c in rows if c["id"] not in ids and
                any(d in ids for d in c.get("depends_on", []))]
    return {"ok": True, "source": source,
            "direct_count": len(direct), "indirect_count": len(indirect),
            "affected": [{"id": c["id"], "path": c["path"],
                          "license": c["license"],
                          "relation": "direct" if c["id"] in ids else "indirect"}
                         for c in direct + indirect],
            "note": "only sidecar-declared sources and processing chains are visible"}


def verify(doc, root):
    rows = doc.get("components", [])
    missing, changed, ok = [], [], []
    for c in rows:
        p = os.path.join(root or doc["root"], c["path"])
        if not os.path.isfile(p):
            missing.append(c["path"])
            continue
        h = _sha(p)
        (ok if h == c["sha256"] else changed).append(c["path"])
    return {"ok": not missing and not changed,
            "total": len(rows), "intact": len(ok),
            "changed": changed, "missing": missing,
            "verdict": "PASS" if not missing and not changed else "FAIL"}


def summary(doc):
    rows = doc.get("components", [])
    return {"ok": True, "count": len(rows),
            "license_summary": doc.get("license_summary", {}),
            "tools": doc.get("tools", {}),
            "with_sidecar": sum(1 for c in rows if c["sidecar"]),
            "watermarked": sum(1 for c in rows if c["watermark"] != "none"),
            "with_dependencies": sum(1 for c in rows if c["depends_on"]),
            "bom_sha256": doc.get("sha256")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("root"); p.add_argument("--out", required=True)
    p.add_argument("--note", default="")
    p = sub.add_parser("query")
    p.add_argument("bom"); p.add_argument("--sha"); p.add_argument("--file")
    p.add_argument("--license", dest="license_name")
    p = sub.add_parser("impact")
    p.add_argument("bom"); p.add_argument("--source", required=True)
    p = sub.add_parser("verify")
    p.add_argument("bom"); p.add_argument("--root", default=None)
    p = sub.add_parser("summary")
    p.add_argument("bom")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        out = build(a.root, a.note)
        if out.get("ok") and a.out:
            os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
    else:
        doc = json.load(open(a.bom, encoding="utf-8"))
        if a.cmd == "query":
            out = query(doc, a.sha, a.file, a.license_name)
        elif a.cmd == "impact":
            out = impact(doc, a.source)
        elif a.cmd == "verify":
            out = verify(doc, a.root)
        else:
            out = summary(doc)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
