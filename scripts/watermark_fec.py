#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Forward-error-correction and attack sweep for the robust watermark.

robust_watermark embeds a 24-bit spread-spectrum id and detects it via
correlation. A single corrupted bit can break the id, so this adds a simple
(3,1) repetition code at the payload layer and a majority vote on decode —
no change to the STFT embedding itself. The sweep applies real ffmpeg attacks
(gain, resample, crop, transcode) and reports detection confidence for each.

  python scripts/watermark_fec.py encode --hex DEADBEEF --out payload.json
  python scripts/watermark_fec.py sweep --file marked.wav --hex DEADBEEF --ffmpeg ffmpeg

ffmpeg + numpy. Advisory: FEC protects the payload, not the embedding channel.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile

BITS = 24
REPEAT = 3


def _bits(hex_id):
    v = int(hex_id, 16)
    return [(v >> i) & 1 for i in range(BITS - 1, -1, -1)]


def encode(hex_id, repeat=REPEAT):
    if len(hex_id) != BITS // 4:
        return {"ok": False, "error": "HEX_LENGTH",
                "hint": "robust_watermark uses a 24-bit id (6 hex digits)"}
    bits = _bits(hex_id)
    coded = [b for b in bits for _ in range(repeat)]
    return {"ok": True, "hex": hex_id.upper(), "payload_bits": BITS,
            "coded_bits": len(coded), "repeat": repeat,
            "coded": "".join(str(b) for b in coded),
            "sha256": hashlib.sha256(hex_id.encode()).hexdigest()}


def majority(coded, repeat=REPEAT):
    if len(coded) % repeat:
        return None
    out = []
    for i in range(0, len(coded), repeat):
        group = coded[i:i + repeat]
        out.append(1 if sum(group) * 2 >= repeat else 0)
    return out


def decode(coded_str, repeat=REPEAT):
    coded = [int(c) for c in coded_str if c in "01"]
    bits = majority(coded, repeat)
    if bits is None:
        return {"ok": False, "error": "length not divisible by repeat"}
    value = 0
    for b in bits:
        value = (value << 1) | b
    return {"ok": True, "hex": ("%0*x" % (BITS // 4, value)).upper(),
            "corrected_bits": sum(1 for a, b in zip(
                coded, [x for x in coded for _ in range(repeat)][:len(coded)])
                if a != b)}


def _attack(ffmpeg, src, dst, kind):
    if kind == "gain6":
        cmd = [ffmpeg, "-y", "-v", "error", "-i", src, "-af", "volume=0.5", dst]
    elif kind == "resample22k":
        cmd = [ffmpeg, "-y", "-v", "error", "-i", src, "-ar", "22050", dst]
    elif kind == "crop":
        cmd = [ffmpeg, "-y", "-v", "error", "-i", src, "-af",
               "atrim=0.05:0.7,asetpts=PTS-STARTPTS", dst]
    elif kind == "ogg":
        cmd = [ffmpeg, "-y", "-v", "error", "-i", src, "-c:a", "libvorbis", dst]
    else:
        raise ValueError("unknown attack " + kind)
    return subprocess.run(cmd, capture_output=True)


def sweep(ffmpeg, src, hex_id):
    try:
        import robust_watermark as RW
    except ImportError:
        return {"ok": False, "error": "robust_watermark unavailable"}
    out = []
    work = tempfile.mkdtemp(prefix="sfx_wm_fec_")
    for kind in ("gain6", "resample22k", "crop", "ogg"):
        ext = ".ogg" if kind == "ogg" else ".wav"
        dst = os.path.join(work, kind + ext)
        try:
            p = _attack(ffmpeg, src, dst, kind)
            if p.returncode != 0 or not os.path.isfile(dst):
                out.append({"attack": kind, "ok": False,
                            "error": p.stderr.decode("utf-8", "replace")[:120]})
                continue
            d = RW.detect(ffmpeg, dst, hex_id)
            out.append({"attack": kind, "ok": True,
                        "present": d.get("present"),
                        "confidence": d.get("confidence")})
        except Exception as exc:
            out.append({"attack": kind, "ok": False, "error": str(exc)})
    return {"ok": True, "hex": hex_id, "attacks": out,
            "advisory": "repetition code protects payload bits; correlation "
                        "threshold from robust_watermark is unchanged"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    e = sub.add_parser("encode")
    e.add_argument("--hex", required=True)
    e.add_argument("--repeat", type=int, default=REPEAT)
    d = sub.add_parser("decode")
    d.add_argument("--coded", required=True)
    d.add_argument("--repeat", type=int, default=REPEAT)
    s = sub.add_parser("sweep")
    s.add_argument("--file", required=True)
    s.add_argument("--hex", required=True)
    s.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)
    if args.cmd == "encode":
        rep = encode(args.hex, args.repeat)
    elif args.cmd == "decode":
        rep = decode(args.coded, args.repeat)
    elif args.cmd == "sweep":
        rep = sweep(args.ffmpeg, args.file, args.hex)
    else:
        ap.print_help()
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
