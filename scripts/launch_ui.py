#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Launch (or drive) the standalone desktop console.

The console is a WPF application under app/ (native Windows UI, software
rendered so it works on machines without a usable GPU compositor). This
launcher is the agent-facing entry point: `launch(tab=..., select=...)` is what
MCP `open_console` and `sfx.py launch_ui` call.

If the console is already running it is focused and switched to the requested
view instead of opening a second window: the request goes through a temp-file
command channel that the running process polls.

Usage:  python scripts/launch_ui.py                        # open the console
        python scripts/launch_ui.py --tab specs            # open on a view
        python scripts/launch_ui.py --select impact_thud   # preselect an item
        python scripts/launch_ui.py --status               # is it running?
        python scripts/launch_ui.py --close                # ask it to quit
        python scripts/launch_ui.py --build                # compile the app
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP_DIR = os.path.join(ROOT, "app")
PROJECT = os.path.join(APP_DIR, "SfxConsole.csproj")
EXE = os.path.join(APP_DIR, "bin", "Release", "net10.0-windows", "win-x64",
                   "SfxConsole.exe")

STATE_PATH = os.path.join(tempfile.gettempdir(), "sfx_console_state.json")
CMD_PATH = os.path.join(tempfile.gettempdir(), "sfx_console_cmd.json")

TABS = ("overview", "library", "specs", "system")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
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


def _dotnet():
    exe = shutil.which("dotnet")
    if exe:
        return exe
    for candidate in (r"C:\Program Files\dotnet\dotnet.exe",
                      r"C:\Program Files (x86)\dotnet\dotnet.exe"):
        if os.path.isfile(candidate):
            return candidate
    return None


def build(force=False):
    """Compile the WPF app. Returns (ok, detail)."""
    if os.path.isfile(EXE) and not force:
        return True, "already built"
    dotnet = _dotnet()
    if not dotnet:
        return False, "dotnet SDK not found; install .NET SDK 10 to build the console"
    if not os.path.isfile(PROJECT):
        return False, "app/SfxConsole.csproj not found"
    proc = subprocess.run([dotnet, "build", "-c", "Release", PROJECT],
                          cwd=APP_DIR, capture_output=True, text=True,
                          timeout=900)
    if proc.returncode != 0:
        tail = (proc.stdout or "")[-800:] + (proc.stderr or "")[-400:]
        return False, "build failed: " + tail.strip()
    return True, "built"


def launch(tab=None, select=None, wait=True, timeout=40.0, rebuild=False):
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

    ok, detail = build(force=rebuild)
    if not ok:
        return {"ok": False, "error": "BUILD_FAILED", "detail": detail}
    if not os.path.isfile(EXE):
        return {"ok": False, "error": "EXE_MISSING", "detail": EXE}

    cmd = [EXE]
    if tab:
        cmd += ["--tab", tab]
    if select:
        cmd += ["--select", select]

    env = dict(os.environ)
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | \
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, close_fds=True,
                            creationflags=flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    result = {"ok": True, "reused": False, "pid": proc.pid}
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
    time.sleep(0.8)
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
    ap.add_argument("--tab", choices=list(TABS), help="initial view")
    ap.add_argument("--select", help="sound id or audio file to preselect")
    ap.add_argument("--status", action="store_true", help="report the running window")
    ap.add_argument("--close", action="store_true", help="ask the window to quit")
    ap.add_argument("--build", action="store_true", help="compile the app and exit")
    ap.add_argument("--rebuild", action="store_true", help="force a rebuild")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args(argv)

    if a.build or a.rebuild:
        ok, detail = build(force=True)
        payload = {"ok": ok, "detail": detail, "exe": EXE}
        print(json.dumps(payload, ensure_ascii=False) if a.json else detail)
        return 0 if ok else 1
    if a.status:
        state = running_state()
        payload = {"running": bool(state), "pid": (state or {}).get("pid")}
        print(json.dumps(payload) if a.json else
              ("running pid %s" % payload["pid"] if state else "not running"))
        return 0 if state else 1
    if a.close:
        print(json.dumps(close(), ensure_ascii=False))
        return 0

    result = launch(tab=a.tab, select=a.select, rebuild=a.rebuild)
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
