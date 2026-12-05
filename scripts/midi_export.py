"""Export cue timecodes to a standard Type-1 MIDI file with a tempo map.

Standard CLI: midi_export.py CUES.json|CUES.csv --out OUT.mid [--bpm 120]
              [--ppq 480] [--note 60] [--channel 9] [--map mapping.json]
              [--velocity 100] [--duration-ms 4000]
Output: JSON on stdout. Pure stdlib writer; no mido dependency.
"""
import argparse
import hashlib
import json
import os
import struct

import beat_grid as BG


def vlq(value):
    v = int(max(0, value))
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.insert(0, (v & 0x7F) | 0x80)
        v >>= 7
    return bytes(out)


def build_events(rows, bpm, ppq, note, channel, mapping, velocity, duration_ms):
    ticks_per_ms = ppq * float(bpm) / 60000.0
    events = []
    for i, r in enumerate(rows):
        j = i + 1
        if mapping and str(r["id"]) in mapping:
            item = mapping[str(r["id"])]
            n = int(item.get("note", note))
            v = int(item.get("velocity", velocity))
        else:
            n = int(note) + (i % 4)
            v = int(velocity)
        if r.get("gain_db") is not None:
            v = max(1, min(127, int(v + float(r["gain_db"]) * 2.0)))
        at = max(0, int(round(float(r["ms"]) * ticks_per_ms)))
        length = max(1, int(round(float(r.get("length_ms", 120)) * ticks_per_ms)))
        events.append({"id": r["id"], "tick": at, "note": max(0, min(127, n)),
                       "velocity": max(1, min(127, v)), "length": length,
                       "off_tick": at + length})
    end_tick = int(round(float(duration_ms) * ticks_per_ms)) if duration_ms else max(
        [e["off_tick"] for e in events] or [ppq * 4])
    return events, end_tick


def write_midi(path, rows, bpm=120.0, ppq=480, note=60, channel=9,
               mapping=None, velocity=100, duration_ms=4000.0):
    events, end_tick = build_events(rows, bpm, ppq, note, channel, mapping,
                                    velocity, duration_ms)
    # Track 0: tempo + time signature. Track 1: note on/off sorted by tick.
    usec = int(round(60000000.0 / float(bpm)))
    tempo = b"\x00\xff\x51\x03" + bytes([(usec >> 16) & 255,
                                         (usec >> 8) & 255, usec & 255])
    sig = b"\x00\xff\x58\x04\x04\x02\x18\x08"
    t0 = tempo + sig + b"\x00\xff\x2f\x00"
    points = []
    for e in events:
        points.append((e["tick"], 1, e))
        points.append((e["off_tick"], 0, e))
    points.sort(key=lambda x: (x[0], x[1]))  # note-off before note-on on ties
    t1 = bytearray()
    prev = 0
    ch = max(0, min(15, int(channel)))
    for tick, kind, e in points:
        t1 += vlq(tick - prev)
        if kind == 1:
            t1 += bytes([0x90 | ch, e["note"], e["velocity"]])
        else:
            t1 += bytes([0x80 | ch, e["note"], 0])
        prev = tick
    t1 += vlq(max(0, end_tick - prev)) + b"\x00\xff\x2f\x00"
    tracks = [bytes(t0), bytes(t1)]

    def chunk(cid, payload):
        return cid + struct.pack(">I", len(payload)) + payload

    header = struct.pack(">HHH", 1, len(tracks), int(ppq))
    data = chunk(b"MThd", header) + b"".join(chunk(b"MTrk", t) for t in tracks)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return {"ok": True, "file": os.path.abspath(path), "bytes": len(data),
            "format": 1, "tracks": len(tracks), "ppq": int(ppq),
            "bpm": float(bpm), "channel": ch, "notes": len(events),
            "events": events[:40],
            "sha256": hashlib.sha256(data).hexdigest()[:16]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cues", nargs="?")
    ap.add_argument("--out", required=True)
    ap.add_argument("--bpm", type=float, default=120.0)
    ap.add_argument("--ppq", type=int, default=480)
    ap.add_argument("--note", type=int, default=60)
    ap.add_argument("--channel", type=int, default=9)
    ap.add_argument("--velocity", type=int, default=100)
    ap.add_argument("--map", dest="mapping")
    ap.add_argument("--duration-ms", type=float, default=4000.0)
    a = ap.parse_args(argv)
    rows = BG.load_cues(a.cues)
    mapping = json.load(open(a.mapping, encoding="utf-8")) if a.mapping else None
    rep = write_midi(a.out, rows, a.bpm, a.ppq, a.note, a.channel, mapping,
                     a.velocity, a.duration_ms)
    rep["cues"] = len(rows)
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
