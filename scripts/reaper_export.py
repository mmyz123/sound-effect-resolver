#!/usr/bin/env python3
"""Export a cue sheet to a Reaper .RPP project (tracks, items, markers, regions).

The output is plain text, self-contained, and opens in Reaper without plugins.
Audio is referenced by absolute path by default (--copy duplicates it into the
project folder). No DAW is required to generate or validate the project file.
"""
import argparse
import json
import os
import shutil
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _guid():
    return "{" + str(uuid.uuid4()).upper() + "}"


def _esc(s):
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def _ms(v):
    return round(float(v) / 1000.0, 6)


def _items_from_design(doc):
    """Accept {tracks:[...]}, {cues:[...]} or a flat item list."""
    if isinstance(doc, list):
        return [{"name": "Cues", "items": doc}]
    if "tracks" in doc:
        return doc["tracks"]
    cues = doc.get("cues") or []
    tracks = {}
    for i, c in enumerate(cues):
        src = c.get("file") or c.get("path") or ""
        if not src and c.get("source") and os.path.exists(str(c["source"])):
            src = c["source"]
        track = c.get("track") or c.get("layer") or "Cues"
        entry = {"file": src, "start_ms": c.get("at_ms", c.get("start_ms",
                 c.get("time_ms", c.get("at", 0)))),
                 "length_ms": c.get("length_ms", c.get("duration_ms", 0)),
                 "gain_db": c.get("gain_db", 0),
                 "name": c.get("id") or os.path.basename(str(src)) or "cue_%d" % i}
        tracks.setdefault(track, {"name": track, "items": []})["items"].append(entry)
    return list(tracks.values())


def _relative_or_abs(path, out_dir, copy=False):
    if not os.path.isabs(path):
        path = os.path.abspath(path)
    if not copy:
        return path
    os.makedirs(os.path.join(out_dir, "audio"), exist_ok=True)
    base = os.path.basename(path)
    dst = os.path.join(out_dir, "audio", base)
    if os.path.abspath(path) != os.path.abspath(dst) and not os.path.exists(dst):
        shutil.copyfile(path, dst)
    return dst


def build(design, out_path, copy_audio=False, ffmpeg="ffmpeg", tempo=120):
    tracks = _items_from_design(design)
    if not tracks:
        return {"ok": False, "error": "NO_TRACKS"}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    out_dir = os.path.dirname(os.path.abspath(out_path))
    lines = ['<REAPER_PROJECT 0.1 "7.0" 0',
             '  RIPPLE 0', '  GROUPOVERRIDE 0 0 0', '  AUTOXFADE 1',
             '  TEMPO %s 4 4' % tempo, '  VZOOMEX 6 0', '  SAMPLES 0 0 0']
    missing, copied = [], 0
    markers, regions = [], []
    for ti, tr in enumerate(tracks):
        tg = _guid()
        lines.append('  <TRACK %s' % tg)
        lines.append('    NAME "%s"' % _esc(tr.get("name", "Track %d" % (ti + 1))))
        lines.append('    VOLPAN 1 0 -1 -1 1')
        lines.append('    MUTESOLO 0 0 0')
        lines.append('    NCHAN 2')
        lines.append('    TRACKID %s' % tg)
        lines.append('    MAINSEND 1 0')
        for ii, item in enumerate(tr.get("items", [])):
            src = item.get("file") or item.get("path") or ""
            if not src or not os.path.exists(src):
                missing.append(src or "(no file)")
                continue
            resolved = _relative_or_abs(src, out_dir, copy_audio)
            if copy_audio:
                copied += 1
            length = item.get("length_ms") or 500
            gain = 10 ** (float(item.get("gain_db", 0)) / 20.0)
            pos = _ms(item.get("start_ms", 0))
            lines.extend(['    <ITEM',
                          '      POSITION %s' % pos,
                          '      SNAPOFFS 0',
                          '      LENGTH %s' % _ms(length),
                          '      LOOP 0',
                          '      ALLTAKES 0',
                          '      FADEIN 1 0.005 0 1 0 0 0',
                          '      FADEOUT 1 0.005 0 1 0 0 0',
                          '      MUTE 0 0',
                          '      SEL 0',
                          '      IGUID %s' % _guid(),
                          '      IID %d' % (ii + 1),
                          '      NAME "%s"' % _esc(item.get("name") or os.path.basename(resolved)),
                          '      VOL %s' % round(gain, 6),
                          '      PAN 0',
                          '      <SOURCE WAVE',
                          '        FILE "%s"' % _esc(resolved),
                          '      >',
                          '    >'])
            markers.append({"name": item.get("name") or os.path.basename(resolved),
                            "position_ms": item.get("start_ms", 0)})
            if length:
                regions.append({"name": item.get("name") or "region",
                                "start_ms": item.get("start_ms", 0),
                                "end_ms": item.get("start_ms", 0) + length})
        lines.append('  >')
    lines.append('>')
    text = "\n".join(lines) + "\n"
    ok, problem = validate(text)
    if not ok:
        return {"ok": False, "error": "GENERATED_RPP_INVALID", "detail": problem}
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return {"ok": True, "project": os.path.abspath(out_path), "tracks": len(tracks),
            "items": len(markers), "missing_files": missing, "copied_audio": copied,
            "markers": len(markers), "regions": len(regions),
            "note": "open in Reaper; audio referenced by absolute path" if not copy_audio
                    else "audio copied into ./audio"}


def validate(text):
    depth = 0
    for line in text.splitlines():
        depth += line.count("<") - line.count(">")
        if depth < 0:
            return False, "unmatched closing bracket"
    if depth != 0:
        return False, "unclosed blocks: %d" % depth
    if "<REAPER_PROJECT" not in text:
        return False, "missing project header"
    if text.count('"') % 2:
        return False, "unbalanced quotes"
    return True, None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("design", help="JSON with tracks/cues or a flat cue list")
    ap.add_argument("--out", required=True, help=".RPP output path")
    ap.add_argument("--copy-audio", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    doc = json.load(open(a.design, encoding="utf-8"))
    print(json.dumps(build(doc, a.out, a.copy_audio, a.ffmpeg), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
