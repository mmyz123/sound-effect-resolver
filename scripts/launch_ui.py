#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Launch the standalone desktop console, auto-picking a Python with tkinter.

The WorkBuddy default venv has numpy but no tkinter; the system Python has
both. This tiny launcher probes candidates and re-execs desktop_ui.py with the
first interpreter that can import tkinter (and, if possible, numpy).

Usage:  python scripts/launch_ui.py
        python scripts/launch_ui.py --check   # print probe results, no window
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(HERE, "desktop_ui.py")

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


def main():
    check_only = "--check" in sys.argv
    ranked = []
    for exe in candidates():
        ok, has_np, out = probe(exe)
        print("[%s] %-70s %s" % ("OK " if ok else "NO ", exe, out))
        if ok:
            ranked.append((has_np, exe))
    if not ranked:
        print("No Python with tkinter found. Install tkinter or use the system Python.")
        return 2
    ranked.sort(key=lambda x: not x[0])  # prefer numpy-capable
    best = ranked[0][1]
    if check_only:
        print("Would launch with:", best)
        return 0
    print("Launching desktop console with:", best)
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.call([best, UI], cwd=os.path.dirname(HERE), env=env)


if __name__ == "__main__":
    sys.exit(main())
