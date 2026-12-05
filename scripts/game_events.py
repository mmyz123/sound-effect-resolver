#!/usr/bin/env python3
"""Game audio event state machine -> FMOD/Wwise-ready event tables.

Pure stdlib, deterministic. A state graph declares states, transitions and
sound events; this tool validates the graph and emits integration artifacts:
an event table, a state transition table, FMOD/Wwise flavoured JSON and CSV.
It does not write to any game project -- it only produces files you choose.
"""
import argparse
import csv
import json
import os
import sys
from collections import deque

SCHEMA = "sfx.game-events.v1"


def _example():
    return {
        "schema": SCHEMA,
        "name": "example_door",
        "states": [
            {"id": "idle", "name": "Idle", "entry": True},
            {"id": "approach", "name": "Approach"},
            {"id": "open", "name": "Open"},
            {"id": "locked", "name": "Locked"},
        ],
        "transitions": [
            {"from": "idle", "to": "approach", "trigger": "player_near", "event": "step_concrete"},
            {"from": "approach", "to": "open", "trigger": "interact", "event": "door_open"},
            {"from": "approach", "to": "locked", "trigger": "locked", "event": "door_locked"},
            {"from": "open", "to": "idle", "trigger": "done", "event": "door_close"},
            {"from": "locked", "to": "idle", "trigger": "done"},
        ],
        "events": [
            {"id": "step_concrete", "assets": ["step_concrete_01.wav", "step_concrete_02.wav"],
             "mode": "random", "avoid_repeat": 1, "priority": 3, "bus": "footsteps",
             "pitch": [0.94, 1.06], "volume_db": [-1.5, 1.5], "max_voices": 4,
             "cooldown_ms": 120},
            {"id": "door_open", "assets": ["door_creak.wav"], "mode": "sequence",
             "avoid_repeat": 0, "priority": 6, "bus": "props", "pitch": [0.98, 1.02],
             "volume_db": [-2, 0], "max_voices": 1, "cooldown_ms": 0},
            {"id": "door_locked", "assets": ["ui_error_buzz.wav"], "mode": "single",
             "priority": 7, "bus": "ui", "max_voices": 1, "cooldown_ms": 200},
            {"id": "door_close", "assets": ["door_thud.wav"], "mode": "single",
             "priority": 5, "bus": "props", "max_voices": 1},
        ],
    }


def validate(doc):
    errors, warnings = [], []
    states = doc.get("states") or []
    events = doc.get("events") or []
    transitions = doc.get("transitions") or []
    sids = [s.get("id") for s in states]
    eids = [e.get("id") for e in events]
    if not states:
        errors.append("no states declared")
    if len(sids) != len(set(sids)):
        errors.append("duplicate state ids")
    if len(eids) != len(set(eids)):
        errors.append("duplicate event ids")
    entries = [s["id"] for s in states if s.get("entry")]
    if states and len(entries) != 1:
        errors.append("exactly one entry state required (got %d)" % len(entries))
    if len(transitions) == 0:
        warnings.append("no transitions: events can only be triggered manually")
    for i, t in enumerate(transitions):
        for key in ("from", "to"):
            if t.get(key) not in sids:
                errors.append("transition %d has unknown %s state: %r" % (i, key, t.get(key)))
        if t.get("event") and t["event"] not in eids:
            errors.append("transition %d references unknown event %r" % (i, t["event"]))
    # reachability from the single entry state
    if entries and sids:
        start = entries[0]
        seen = {start}
        q = deque([start])
        adj = {}
        for t in transitions:
            if t.get("from") in sids and t.get("to") in sids:
                adj.setdefault(t["from"], []).append(t["to"])
        while q:
            cur = q.popleft()
            for nxt in adj.get(cur, []):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        for sid in sids:
            if sid not in seen:
                warnings.append("state %r unreachable from entry %r" % (sid, start))
    for e in events:
        eid = e.get("id", "?")
        if not e.get("assets"):
            errors.append("event %r has no assets" % eid)
        mode = e.get("mode", "single")
        if mode not in ("single", "random", "sequence", "blend"):
            errors.append("event %r has unsupported mode %r" % (eid, mode))
        if mode in ("random", "sequence", "blend") and len(e.get("assets", [])) < 2:
            warnings.append("event %r uses %s with one asset" % (eid, mode))
        ar = e.get("avoid_repeat", 0)
        if not isinstance(ar, int) or ar < 0:
            errors.append("event %r avoid_repeat must be a non-negative int" % eid)
        elif ar >= len(e.get("assets", [])):
            warnings.append("event %r avoid_repeat >= asset count disables variation" % eid)
        if e.get("pitch") and (len(e["pitch"]) != 2 or e["pitch"][0] > e["pitch"][1]):
            errors.append("event %r has invalid pitch range" % eid)
        if e.get("volume_db") and (len(e["volume_db"]) != 2 or e["volume_db"][0] > e["volume_db"][1]):
            errors.append("event %r has invalid volume_db range" % eid)
        if e.get("cooldown_ms", 0) < 0 or e.get("max_voices", 1) < 1:
            errors.append("event %r has invalid voice/cooldown limits" % eid)
    return {"errors": errors, "warnings": warnings, "ok": not errors}


def build(doc, out_dir):
    """Build all artifacts. Returns a JSON-serialisable report."""
    report = validate(doc)
    if not report["ok"]:
        return {"ok": False, "validation": report}
    os.makedirs(out_dir, exist_ok=True)
    states = {s["id"]: s for s in doc["states"]}
    events = {e["id"]: e for e in doc["events"]}

    event_rows = []
    for e in doc["events"]:
        event_rows.append({
            "id": e["id"],
            "name": e.get("name") or e["id"],
            "mode": e.get("mode", "single"),
            "assets": list(e["assets"]),
            "avoid_repeat": int(e.get("avoid_repeat", 0)),
            "priority": int(e.get("priority", 5)),
            "bus": e.get("bus", "master"),
            "pitch_min": (e.get("pitch") or [1, 1])[0],
            "pitch_max": (e.get("pitch") or [1, 1])[1],
            "volume_min_db": (e.get("volume_db") or [0, 0])[0],
            "volume_max_db": (e.get("volume_db") or [0, 0])[1],
            "max_voices": int(e.get("max_voices", 1)),
            "cooldown_ms": int(e.get("cooldown_ms", 0)),
            "loop": bool(e.get("loop", False)),
        })
    state_rows = [{
        "from": t["from"], "to": t["to"], "trigger": t.get("trigger", ""),
        "event": t.get("event", ""), "from_name": states[t["from"]].get("name", ""),
        "to_name": states[t["to"]].get("name", ""),
    } for t in doc.get("transitions", [])]

    fmod = {"format": "fmod_event_table_v1", "project": doc.get("name", "unnamed"),
            "events": [{
                "path": "event:/" + r["bus"] + "/" + r["id"],
                "playback_mode": r["mode"], "priority": r["priority"],
                "max_voices": r["max_voices"], "bus": "bus:/" + r["bus"],
                "parameters": {
                    "pitch": [r["pitch_min"], r["pitch_max"]],
                    "volume_db": [r["volume_min_db"], r["volume_max_db"]],
                },
                "assets": r["assets"], "avoid_repeat": r["avoid_repeat"],
                "cooldown_ms": r["cooldown_ms"],
            } for r in event_rows]}
    wwise = {"format": "wwise_event_table_v1", "project": doc.get("name", "unnamed"),
             "events": [{
                 "name": "Play_" + r["id"], "action": "Play",
                 "target": r["id"], "container": r["mode"],
                 "random_container_settings": {"avoid_repeat": r["avoid_repeat"],
                                               "global_limiter": r["max_voices"]},
                 "output_bus": r["bus"], "priority": r["priority"],
                 "pitch_offset": [r["pitch_min"], r["pitch_max"]],
                 "volume_offset_db": [r["volume_min_db"], r["volume_max_db"]],
                 "sources": r["assets"],
             } for r in event_rows]}

    written = []
    for name, obj in (("events.json", event_rows), ("states.json", state_rows),
                      ("fmod_events.json", fmod), ("wwise_events.json", wwise)):
        p = os.path.join(out_dir, name)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        written.append(name)
    csv_path = os.path.join(out_dir, "events.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(event_rows[0].keys()))
        w.writeheader()
        for r in event_rows:
            row = dict(r)
            row["assets"] = "|".join(row["assets"])
            w.writerow(row)
    written.append("events.csv")
    return {"ok": True, "out_dir": os.path.abspath(out_dir), "files": written,
            "states": len(states), "events": len(event_rows),
            "transitions": len(state_rows), "validation": report}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("design", nargs="?", help="state-machine JSON; omit with --example")
    ap.add_argument("--out", help="output directory")
    ap.add_argument("--example", action="store_true", help="print an example design")
    ap.add_argument("--validate-only", action="store_true")
    a = ap.parse_args(argv)
    if a.example:
        print(json.dumps(_example(), ensure_ascii=False, indent=2))
        return 0
    if not a.design:
        ap.error("design JSON required (or use --example)")
    doc = json.load(open(a.design, encoding="utf-8"))
    if a.validate_only:
        print(json.dumps(validate(doc), ensure_ascii=False, indent=2))
        return 0
    if not a.out:
        ap.error("--out is required")
    print(json.dumps(build(doc, a.out), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
