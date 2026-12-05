#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export cue/timeline data to interchange formats DAWs actually import.

Formats:
  fcp7   Final Cut Pro 7 XML — importable by Premiere Pro, DaVinci Resolve,
         Final Cut Pro (XML import) and many NLEs. One audio track, clips at
         absolute timecodes with gain, and a marker for each cue.
  omfcsv Simple Open Media Framework-style cue sheet (CSV) for hand-off to
         audio post tools that do not parse FCP7 XML.

Input is a cues JSON list (same shape compose.py / cue_sheet.py use):
  [{"value": "path/to.wav", "at_ms": 0, "length_ms": 500,
    "gain_db": -3, "description": "confirm", "source": "library",
    "license": "CC0"}]
The `value` field is resolved directly when it is a path that exists.

Commands:
  export CUES.json --format fcp7 --out sequence.xml [--name SEQ] [--fps 24]
                   [--audio-root DIR] [--copy-audio DIR]
  export CUES.json --format omfcsv --out cues.csv
  inspect FILE                  # parse back an FCP7 XML and count clips
"""
import argparse
import csv
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET
import xml.sax.saxutils as XU

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _tc(ms, fps=24.0):
    ms = max(0.0, float(ms))
    frames = int(round(ms / 1000.0 * fps))
    h, frames = divmod(frames, int(3600 * fps))
    m, frames = divmod(frames, int(60 * fps))
    s, f = divmod(frames, int(fps))
    return "%02d:%02d:%02d:%02d" % (h, m, s, f)


def _resolve_audio(value, audio_root, copy_dir=None):
    if not value:
        return None
    p = value if os.path.isabs(value) else (
        os.path.join(audio_root, value) if audio_root else value)
    if copy_dir and os.path.isfile(p):
        os.makedirs(copy_dir, exist_ok=True)
        dst = os.path.join(copy_dir, os.path.basename(p))
        if os.path.abspath(dst) != os.path.abspath(p) and not os.path.exists(dst):
            shutil.copyfile(p, dst)
        return os.path.abspath(dst)
    return os.path.abspath(p) if os.path.isfile(p) else os.path.abspath(p)


def _wav_info(path):
    import wave
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes(), w.getframerate(), w.getnchannels()
    except Exception:
        return 0, 48000, 1


def export_fcp7(cues, out, name="sfx_sequence", fps=24.0, audio_root=None,
                copy_audio=None):
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    clips = []
    for i, c in enumerate(cues, 1):
        value = c.get("value") or c.get("file") or c.get("source_path")
        path = _resolve_audio(value, audio_root, copy_audio)
        frames, sr, ch = _wav_info(path) if path and os.path.isfile(path) else (0, 48000, 1)
        dur_ms = float(c.get("length_ms") or (frames / float(sr) * 1000.0 if sr else 500.0))
        start_ms = float(c.get("at_ms") or c.get("ms") or 0.0)
        gain = float(c.get("gain_db") or 0.0)
        desc = c.get("description") or c.get("id") or os.path.basename(path or "")
        clips.append({"i": i, "path": path, "start": start_ms, "dur": dur_ms,
                      "gain": gain, "desc": desc, "frames": frames, "sr": sr,
                      "ch": ch, "license": c.get("license", ""),
                      "src": c.get("source", "")})

    total_ms = max([c["start"] + c["dur"] for c in clips], default=1000.0)
    total_frames = int(round(total_ms / 1000.0 * fps)) + 1
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<fcp version="7.0.0">',
             '  <xmeml version="4">',
             '    <sequence id="sfx-seq" name=%s duration="%d">' %
             (XU.quoteattr(name), total_frames),
             '      <rate><timebase>%d</timebase><ntsc>FALSE</ntsc></rate>' % int(fps),
             '      <name>%s</name>' % XU.escape(name),
             '      <duration>%d</duration>' % total_frames,
             '      <timecode>',
             '        <string>00:00:00:00</string>',
             '        <frame>0</frame>',
             '        <displayFormat>NDF</displayFormat>',
             '        <rate><timebase>%d</timebase><ntsc>FALSE</ntsc></rate>' % int(fps),
             '      </timecode>',
             '      <media>',
             '        <audio>',
             '          <numOutputChannels>2</numOutputChannels>',
             '          <format><sampleRate>%d</sampleRate><sampleFormat>16</sampleFormat>' % 48000,
             '            <channels>2</channels><format>liner</format></format>',
             '          <track id="sfx-audio-1">']
    for c in clips:
        in_frame = int(round(c["start"] / 1000.0 * fps))
        out_frame = in_frame + max(1, int(round(c["dur"] / 1000.0 * fps)))
        file_frames = c["frames"] if c["frames"] > 0 else max(1, out_frame - in_frame)
        vol = 10 ** (c["gain"] / 20.0)
        lines += [
            '            <clip id="clip-%d" name=%s>' %
            (c["i"], XU.quoteattr(c["desc"])),
            '              <start>%d</start><end>%d</end><in>0</in><out>%d</out>' %
            (in_frame, out_frame, min(file_frames, out_frame - in_frame)),
            '              <duration>%d</duration>' % (out_frame - in_frame),
            '              <volume><level>%s</level></volume>' % vol,
            '              <file id="file-%d" name=%s>' %
            (c["i"], XU.quoteattr(os.path.basename(c["path"] or ""))),
            '                <pathurl>%s</pathurl>' %
            XU.escape("file://" + (c["path"] or "").replace("\\", "/")),
            '                <rate><timebase>%d</timebase><ntsc>FALSE</ntsc></rate>' % int(fps),
            '                <media><audio><sampleCount>%d</sampleCount>' % c["frames"],
            '                  <expansion>none</expansion>',
            '                  <format><sampleRate>%d</sampleRate>' % c["sr"],
            '                    <sampleFormat>16</sampleFormat><channels>%d</channels>' % c["ch"],
            '                    <format>liner</format></format></audio></media>',
            '              </file>',
            '            </clip>']
    lines += [
        '          </track>',
        '        </audio>',
        '        <markers>',
    ]
    for c in clips:
        lines.append('          <marker id="marker-%d" name=%s start="%d" end="%d" in="0" out="0" comment=%s/>' %
                     (c["i"], XU.quoteattr(c["desc"]),
                      int(round(c["start"] / 1000.0 * fps)),
                      int(round(c["start"] / 1000.0 * fps)),
                      XU.quoteattr("%s %s" % (c["src"], c["license"]))))
    lines += ['        </markers>', '      </media>', '    </sequence>',
              '  </xmeml>', '</fcp>']
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    # Validate our own output before reporting success.
    ET.parse(out)
    return {"ok": True, "format": "fcp7", "file": os.path.abspath(out),
            "sequence": name, "fps": fps, "clips": len(clips),
            "duration_ms": round(total_ms, 2),
            "duration_tc": _tc(total_ms, fps),
            "missing_audio": [c["path"] for c in clips
                              if not c["path"] or not os.path.isfile(c["path"])],
            "copy_audio": bool(copy_audio)}


def export_omfcsv(cues, out):
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["#", "in_tc", "out_tc", "duration_ms", "gain_db",
                    "file", "description", "license"])
        for i, c in enumerate(cues, 1):
            start = float(c.get("at_ms") or c.get("ms") or 0.0)
            dur = float(c.get("length_ms") or 500.0)
            w.writerow([i, _tc(start), _tc(start + dur), round(dur, 2),
                        c.get("gain_db", 0),
                        c.get("value") or c.get("file") or "",
                        c.get("description") or c.get("id") or "",
                        c.get("license", "")])
    return {"ok": True, "format": "omfcsv", "file": os.path.abspath(out),
            "rows": len(cues)}


def inspect(path):
    try:
        root = ET.parse(path).getroot()
    except Exception as e:
        return {"ok": False, "error": str(e)}
    seq = root.find(".//sequence")
    clips = root.findall(".//clip")
    markers = root.findall(".//marker")
    return {"ok": True, "file": os.path.abspath(path),
            "sequence": seq.get("name") if seq is not None else None,
            "clips": len(clips), "markers": len(markers)}


def _load_cues(path):
    doc = json.load(open(path, encoding="utf-8"))
    if isinstance(doc, dict):
        doc = doc.get("cues") or doc.get("layers") or doc.get("rows") or []
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("export")
    p.add_argument("cues")
    p.add_argument("--format", choices=["fcp7", "omfcsv"], default="fcp7")
    p.add_argument("--out", required=True)
    p.add_argument("--name", default="sfx_sequence")
    p.add_argument("--fps", type=float, default=24.0)
    p.add_argument("--audio-root", default=None)
    p.add_argument("--copy-audio", default=None)
    p = sub.add_parser("inspect")
    p.add_argument("file")
    a = ap.parse_args(argv)
    if a.cmd == "inspect":
        out = inspect(a.file)
    else:
        cues = _load_cues(a.cues)
        out = (export_fcp7(cues, a.out, a.name, a.fps, a.audio_root, a.copy_audio)
               if a.format == "fcp7" else export_omfcsv(cues, a.out))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
