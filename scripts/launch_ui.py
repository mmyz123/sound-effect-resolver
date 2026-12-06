#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Launch (or drive) the standalone desktop console.

The WorkBuddy default venv has numpy but no tkinter; the system Python has both.
This launcher probes candidates and re-execs desktop_ui.py with the first
interpreter that can import tkinter (and, if possible, numpy).

It is also the Agent entry point: an agent calls `launch(tab=..., select=...)`
(via MCP `open_console` or `sfx.py launch_ui`). If a console is already running,
the request is delivered over a temp-file command channel — the existing window
is focused and switched instead of opening a second one.

Usage:  python scripts/launch_ui.py                        # open the console
        python scripts/launch_ui.py --tab specs            # open on a view
        python scripts/launch_ui.py --select impact_thud   # preselect an item
        python scripts/launch_ui.py --check                # probe interpreters
        python scripts/launch_ui.py --status               # is it running?
        python scripts/launch_ui.py --close                # ask it to quit
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(HERE, "desktop_ui.py")
ROOT = os.path.dirname(HERE)

STATE_PATH = os.path.join(tempfile.gettempdir(), "sfx_console_state.json")
CMD_PATH = os.path.join(tempfile.gettempdir(), "sfx_console_cmd.json")

PROBE = (
    "import sys,tkinter;"
    "n=True\n"
    "try:\n import numpy\nexcept Exception:\n n=False\n"
    "print(('TK',tkinter.TkVersion,'NP',n))"
)


def candidates():
    seen = set()
    out = []
    here = sys.executable
    if here:
        out.append(here)
    # Windows: stable user installs known to ship tkinter.
    for p in (
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Python", "bin", "python.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft",
                     "WindowsApps", "python.exe"),
    ):
        if p and os.path.isfile(p):
            out.append(p)
    for exe in ("python", "python3", "py"):
        out.append(exe)
    for p in out:
        key = p.lower()
        if key not in seen:
            seen.add(key)
            yield p


def probe(exe):
    try:
        r = subprocess.run([exe, "-c", PROBE], capture_output=True,
                           text=True, timeout=20)
        if r.returncode == 0 and "TK" in r.stdout:
            has_np = "'NP', True" in r.stdout or "\"NP\", True" in r.stdout
            return True, has_np, r.stdout.strip()
    except Exception:
        pass
    return False, False, ""


def pick_interpreter():
    ranked = []
    for exe in candidates():
        ok, has_np, out = probe(exe)
        if ok:
            ranked.append((has_np, exe, out))
    if not ranked:
        return None, ""
    ranked.sort(key=lambda x: not x[0])  # prefer numpy-capable
    return ranked[0][1], ranked[0][2]


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh)
    os.replace(tmp, path)


def _pid_alive(pid):
    if not pid:
        return False
    if sys.platform == "win32":
        try:
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % int(pid)],
                                 capture_output=True, timeout=15).stdout
            # tasklist prints in the OEM code page; match on the ASCII digits.
            return str(int(pid)).encode() in out
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def running_state():
    """Return the live console state dict, or None."""
    state = read_json(STATE_PATH, {})
    if state.get("pid") and _pid_alive(state["pid"]):
        return state
    if os.path.isfile(STATE_PATH):
        try:
            os.remove(STATE_PATH)
        except Exception:
            pass
    return None


def _send(req):
    seq = int(read_json(CMD_PATH, {}).get("seq", 0) or 0) + 1
    req = dict(req)
    req["seq"] = seq
    write_json(CMD_PATH, req)
    return seq


def launch(tab=None, select=None, wait=True, timeout=25.0):
    """Open the console, or focus the running one. Agent-facing entry point."""
    req = {}
    if tab:
        req["tab"] = tab
    if select:
        req["select"] = select

    state = running_state()
    if state:
        _send(req)
        return {"ok": True, "reused": True, "pid": state.get("pid"),
                "detail": "delivered to the running console"}

    exe, probe_out = pick_interpreter()
    if not exe:
        return {"ok": False, "error": "NO_TKINTER",
                "detail": "no Python with tkinter found; install tkinter or use the system Python"}

    cmd = [exe, UI]
    if tab:
        cmd += ["--tab", tab]
    if select:
        cmd += ["--select", select]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | \
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, close_fds=True,
                            creationflags=flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    result = {"ok": True, "reused": False, "pid": proc.pid,
              "interpreter": exe, "probe": probe_out}
    if not wait:
        return result
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = read_json(STATE_PATH, {})
        if state.get("pid"):
            result["ready"] = True
            result["pid"] = state["pid"]
            return result
        if proc.poll() is not None:
            result.update({"ok": False, "error": "EXITED",
                           "detail": "console exited before signalling ready "
                                     "(code %s)" % proc.returncode})
            return result
        time.sleep(0.25)
    result["ready"] = False
    return result


def close():
    state = running_state()
    if not state:
        return {"ok": True, "detail": "not running"}
    _send({"tab": "__quit__"})
    time.sleep(0.6)
    if _pid_alive(state.get("pid")):
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(int(state["pid"])), "/F"],
                               capture_output=True, timeout=15)
            else:
                os.kill(int(state["pid"]), 15)
        except Exception:
            pass
    try:
        os.remove(STATE_PATH)
    except Exception:
        pass
    return {"ok": True, "detail": "closed pid %s" % state.get("pid")}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Launch or drive the desktop console")
    ap.add_argument("--tab", help="overview | library | specs | system")
    ap.add_argument("--select", help="sound id or audio file to preselect")
    ap.add_argument("--check", action="store_true", help="probe interpreters and exit")
    ap.add_argument("--status", action="store_true", help="report the running window")
    ap.add_argument("--close", action="store_true", help="ask the window to quit")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args(argv)

    if a.check:
        found = False
        for exe in candidates():
            ok, has_np, out = probe(exe)
            print("[%s] %-70s %s" % ("OK " if ok else "NO ", exe, out))
            found = found or ok
        if not found:
            print("No Python with tkinter found.")
            return 2
        return 0
    if a.status:
        state = running_state()
        payload = {"running": bool(state), "pid": (state or {}).get("pid")}
        print(json.dumps(payload) if a.json else
              ("running pid %s" % payload["pid"] if state else "not running"))
        return 0 if state else 1
    if a.close:
        print(json.dumps(close(), ensure_ascii=False))
        return 0

    result = launch(tab=a.tab, select=a.select)
    if a.json or not sys.stdout.isatty():
        print(json.dumps(result, ensure_ascii=False))
    else:
        if result.get("ok"):
            print(("已复用运行中的窗口" if result.get("reused")
                   else "已打开控制台") + " (pid %s)" % result.get("pid"))
        else:
            print("打开失败：%s" % result.get("detail"))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
