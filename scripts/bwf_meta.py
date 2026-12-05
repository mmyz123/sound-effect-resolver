#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Broadcast Wave Format (BWF) bext metadata: read, write, audit.

ffmpeg's -metadata comment survives in many tools but is not the professional
delivery standard. BWF bext is what sound libraries, DAWs and broadcast
playout expect. This module edits the RIFF chunk directly: no re-encode,
no sample change, stdlib only.

Commands:
  show  FILE
  write FILE [--description ...] [--originator ...] [--license ...]
             [--source ...] [--id ...] [--date YYYY-MM-DD] [--time HH:MM:SS]
             [--timeref N] [--out DST]        (default: in place)
  audit DIR [--strict]                        (bext presence + key fields)
"""

import argparse
import datetime
import json
import os
import struct
import sys

BEXT_SIZE = 602


def _fixed(text, size):
    raw = (text or "").encode("latin-1", "replace")[:size]
    return raw + b"\x00" * (size - len(raw))


def _cstr(raw):
    return raw.split(b"\x00", 1)[0].decode("latin-1", "replace").strip()


def chunks(data):
    """Yield (id, payload) from a RIFF/WAVE stream."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    pos = 12
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]
        size = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        start = pos + 8
        end = min(start + size, len(data))
        yield cid.decode("latin-1", "replace"), data[start:end]
        pos = start + size + (size & 1)
        if size & 1 and pos > len(data):
            break


def read(path):
    with open(path, "rb") as f:
        data = f.read()
    info = {"file": os.path.abspath(path), "bytes": len(data),
            "chunks": [], "bext": None, "provenance": None}
    for cid, payload in chunks(data):
        info["chunks"].append({"id": cid, "size": len(payload)})
        if cid == "sfxp":
            try:
                info["provenance"] = json.loads(payload.decode("utf-8"))
            except Exception:  # noqa: BLE001
                info["provenance"] = {"error": "unparseable sfxp chunk"}
        if cid == "bext" and info["bext"] is None and len(payload) >= 288:
            b = payload
            info["bext"] = {
                "description": _cstr(b[0:256]),
                "originator": _cstr(b[256:288]),
                "originator_reference": _cstr(b[288:320]),
                "origination_date": _cstr(b[320:330]),
                "origination_time": _cstr(b[330:338]),
                "time_reference": struct.unpack("<Q", b[338:346])[0],
                "version": struct.unpack("<H", b[346:348])[0],
                "umid_present": any(b[348:412]),
            }
    info["has_bext"] = info["bext"] is not None
    return info


def _build_bext(description="", originator="", reference="", date="", time="",
                timeref=0):
    today = datetime.datetime.now(datetime.timezone.utc)
    date = date or today.strftime("%Y-%m-%d")
    time = time or today.strftime("%H:%M:%S")
    b = bytearray()
    b += _fixed(description, 256)
    b += _fixed(originator, 32)
    b += _fixed(reference, 32)
    b += _fixed(date, 10)
    b += _fixed(time, 8)
    b += struct.pack("<Q", int(timeref) & 0xFFFFFFFFFFFFFFFF)
    b += struct.pack("<H", 1)
    b += b"\x00" * 64            # UMID
    b += b"\x00" * (BEXT_SIZE - len(b))
    return bytes(b[:BEXT_SIZE])


def write(path, out=None, description=None, originator=None, reference=None,
          license_name=None, source=None, id_=None, date=None, time=None,
          timeref=0):
    """Insert/replace bext as the first chunk. Returns a report."""
    with open(path, "rb") as f:
        data = f.read()
    parts = list(chunks(data))
    existing = next((p for cid, p in parts if cid == "bext"), b"")
    old = None
    if len(existing) >= 288:
        old = {
            "description": _cstr(existing[0:256]),
            "originator": _cstr(existing[256:288]),
            "reference": _cstr(existing[288:320]),
            "date": _cstr(existing[320:330]),
            "time": _cstr(existing[330:338]),
            "timeref": struct.unpack("<Q", existing[338:346])[0],
        }
    description = description if description is not None else (old or {}).get("description", "")
    originator = originator if originator is not None else (old or {}).get("originator", "")
    reference = reference if reference is not None else (old or {}).get("reference", "")
    date = date if date is not None else (old or {}).get("date", "")
    time = time if time is not None else (old or {}).get("time", "")
    timeref = timeref if timeref else (old or {}).get("timeref", 0)

    # bext fields are tiny by spec; keep the full provenance in a dedicated
    # RIFF chunk so license/source/id never get silently truncated.
    prov = {}
    for cid, payload in parts:
        if cid == "sfxp":
            try:
                prov = json.loads(payload.decode("utf-8"))
            except Exception:  # noqa: BLE001
                prov = {}
    prov = dict(prov)
    if license_name:
        prov["license"] = license_name
    if source:
        prov["source"] = source
    if id_:
        prov["id"] = id_
    if source and not originator:
        originator = source

    short_license = {"commercial_safe": "cs", "royalty_free": "rf",
                     "non_commercial": "nc"}.get(license_name,
                                                  (license_name or "")[:8])
    tags = []
    if id_:
        tags.append("id=" + str(id_))
    if license_name:
        tags.append("lic=" + short_license)
    if tags:
        reference = ";".join(tags)[:32]

    bext = _build_bext(description, originator, reference, date, time, timeref)
    body = b"WAVE" + b"bext" + struct.pack("<I", len(bext)) + bext
    for cid, payload in parts:
        if cid in ("bext", "sfxp"):
            continue
        body += cid.encode("latin-1") + struct.pack("<I", len(payload)) + payload
        if len(payload) & 1:
            body += b"\x00"
    if prov:
        pp = json.dumps(prov, ensure_ascii=False).encode("utf-8")
        body += b"sfxp" + struct.pack("<I", len(pp)) + pp
        if len(pp) & 1:
            body += b"\x00"
    result = b"RIFF" + struct.pack("<I", len(body)) + body
    dst = out or path
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "wb") as f:
        f.write(result)
    info = read(dst)
    before = [p for c, p in parts if c in ("fmt ", "data")]
    after = [p for c, p in chunks(result) if c in ("fmt ", "data")]
    return {"file": os.path.abspath(dst), "replaced_existing": old is not None,
            "bytes": len(result), "bext": info["bext"],
            "provenance": info["provenance"], "audio_unchanged": before == after}


def audit(dir_, strict=False):
    files = []
    for root, _dirs, names in os.walk(dir_):
        for n in sorted(names):
            if n.lower().endswith(".wav"):
                files.append(os.path.join(root, n))
    rows = []
    for p in files:
        try:
            info = read(p)
            b = info["bext"] or {}
            missing = [k for k in ("description", "originator",
                                   "origination_date") if not b.get(k)]
            rows.append({"file": os.path.relpath(p, dir_), "has_bext": info["has_bext"],
                         "missing": missing,
                         "description": b.get("description", ""),
                         "originator": b.get("originator", "")})
        except Exception as e:  # noqa: BLE001
            rows.append({"file": os.path.relpath(p, dir_), "has_bext": False,
                         "missing": ["unreadable"], "error": str(e)})
    return {"dir": os.path.abspath(dir_), "wav_count": len(rows),
            "with_bext": sum(1 for r in rows if r["has_bext"]),
            "issue_count": sum(1 for r in rows if not r["has_bext"] or r["missing"]),
            "strict": strict, "rows": rows,
            "ok": not strict or all(r["has_bext"] and not r["missing"] for r in rows)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["show", "write", "audit"])
    ap.add_argument("path")
    ap.add_argument("--out")
    ap.add_argument("--description")
    ap.add_argument("--originator")
    ap.add_argument("--reference")
    ap.add_argument("--license")
    ap.add_argument("--source")
    ap.add_argument("--id")
    ap.add_argument("--date")
    ap.add_argument("--time")
    ap.add_argument("--timeref", type=int, default=0)
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args(argv)

    if a.command == "show":
        print(json.dumps(read(a.path), ensure_ascii=False, indent=2))
        return 0
    if a.command == "audit":
        print(json.dumps(audit(a.path, a.strict), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(write(a.path, a.out, a.description, a.originator,
                           a.reference, a.license, a.source, a.id,
                           a.date, a.time, a.timeref), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
