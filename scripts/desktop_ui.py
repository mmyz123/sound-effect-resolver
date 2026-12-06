#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standalone desktop console for sound-effect-resolver.

A real OS window (Tkinter), NOT an in-agent widget. Shows the deliverables and
project information: feature catalog, sound library, generated packs, waveform
preview, playback, and data-driven ad slots (banner + pre-roll) configured in
references/ads.json.

Launch:  python scripts/launch_ui.py                    # auto-picks a Python with tkinter
         python scripts/desktop_ui.py --tab specs --select specs_output/x/y.wav

Agents drive the window through `open_console` (MCP) / `sfx.py launch_ui` (CLI),
which calls launch_ui.launch(). A second launch focuses the running window and
applies the requested tab/selection instead of opening another one.

Core deps: Python stdlib + tkinter. ffmpeg optional (ogg/mp3 decode + play).
"""

import argparse
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
import webbrowser
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox

try:  # Windows only; playback falls back to the OS default player elsewhere.
    import winsound
except ImportError:  # pragma: no cover
    winsound = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CATALOG_PATH = os.path.join(ROOT, "references", "feature-catalog.json")
ADS_PATH = os.path.join(ROOT, "references", "ads.json")
LIB_INDEX = os.path.join(ROOT, "library", "index.json")
BANK_INDEX = os.path.join(ROOT, "library", "procedural_bank.json")
SPECS_DIR = os.path.join(ROOT, "specs_output")
SOUNDS_DIR = os.path.join(ROOT, "library", "sounds")

# Inter-process channel shared with launch_ui.py (temp dir, never the repo).
STATE_PATH = os.path.join(tempfile.gettempdir(), "sfx_console_state.json")
CMD_PATH = os.path.join(tempfile.gettempdir(), "sfx_console_cmd.json")

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aif", ".aiff")

TABS = ("overview", "library", "specs", "system")
TAB_LABELS = {"overview": "功能总览", "library": "音效库",
              "specs": "生成产物", "system": "系统信息"}

# ---------------------------------------------------------------------------
# design tokens
# ---------------------------------------------------------------------------
C = {
    "app": "#F3F5FA",
    "rail": "#0F1626",
    "rail_hover": "#1B2438",
    "rail_text": "#8794AC",
    "rail_active": "#FFFFFF",
    "surface": "#FFFFFF",
    "surface_alt": "#F7F9FC",
    "border": "#E3E8F1",
    "text": "#111827",
    "text2": "#566076",
    "muted": "#8B94A7",
    "primary": "#2B59E8",
    "primary_hover": "#1E45C4",
    "primary_soft": "#EDF1FE",
    "wave": "#2B59E8",
    "wave_hi": "#7FA0FF",
    "ok": "#0F9D58",
    "warn": "#B9760B",
    "grid": "#EFF2F7",
}

FAMILY = "Microsoft YaHei UI"
F_SMALL = (FAMILY, 9)
F_SMALL_B = (FAMILY, 9, "bold")
F_BODY = (FAMILY, 10)
F_BODY_B = (FAMILY, 10, "bold")
F_H3 = (FAMILY, 12, "bold")
F_H2 = (FAMILY, 15, "bold")
F_H1 = (FAMILY, 19, "bold")
F_NUM = ("Segoe UI", 22, "bold")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def save_json(path, obj):
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)
        return True
    except Exception:
        return False


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    roots = [
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("ProgramFiles", ""),
    ]
    for base in roots:
        if not base:
            continue
        winget = os.path.join(base, "Microsoft", "WinGet", "Packages")
        if os.path.isdir(winget):
            for pkg in os.listdir(winget):
                if "ffmpeg" not in pkg.lower():
                    continue
                for dirpath, _dirs, files in os.walk(os.path.join(winget, pkg)):
                    for fn in files:
                        if fn.lower() == "ffmpeg.exe":
                            return os.path.join(dirpath, fn)
    return None


def resolve_asset(value):
    """Resolve an ad image path: absolute, project-relative, or http(s)."""
    if not value:
        return "", None
    if value.lower().startswith(("http://", "https://")):
        try:
            suffix = os.path.splitext(value.split("?")[0])[1] or ".png"
            fd, tmp = tempfile.mkstemp(prefix="sfx_ad_", suffix=suffix)
            os.close(fd)
            urllib.request.urlretrieve(value, tmp)
            return tmp, tmp
        except Exception:
            return "", None
    path = value if os.path.isabs(value) else os.path.join(ROOT, value)
    return (path if os.path.isfile(path) else ""), None


def decode_pcm(path, ffmpeg, sr=16000):
    """Return (mono floats, sample_rate) via wave (wav) or ffmpeg (others)."""
    if path.lower().endswith(".wav"):
        try:
            with wave.open(path, "rb") as wf:
                nch, sw, rate, frames = (wf.getnchannels(), wf.getsampwidth(),
                                         wf.getframerate(), wf.getnframes())
                raw = wf.readframes(frames)
            if sw == 2:
                vals = struct.unpack("<%dh" % (len(raw) // 2), raw)
                sig = [v / 32768.0 for v in vals]
            elif sw == 1:
                sig = [(b - 128) / 128.0 for b in raw]
            else:
                sig = []
            if sig and nch > 1:
                sig = [sum(sig[i:i + nch]) / nch for i in range(0, len(sig), nch)]
            return sig, rate
        except Exception:
            pass
    if not ffmpeg:
        return [], 0
    try:
        proc = subprocess.run(
            [ffmpeg, "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr),
             "-f", "f32le", "-"], capture_output=True, timeout=60)
        if proc.returncode != 0:
            return [], 0
        raw = proc.stdout
        sig = struct.unpack("<%df" % (len(raw) // 4), raw[:len(raw) // 4 * 4])
        return list(sig), sr
    except Exception:
        return [], 0


def play_audio(path, ffmpeg):
    """Play a clip. Pre-roll is handled by the App before calling this."""
    target = path
    tmp = None
    if not path.lower().endswith(".wav"):
        if not ffmpeg:
            return False, "需要 ffmpeg 才能播放该格式"
        fd, tmp = tempfile.mkstemp(prefix="sfx_play_", suffix=".wav")
        os.close(fd)
        proc = subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-i", path, "-ar", "44100", tmp],
            capture_output=True, timeout=60)
        if proc.returncode != 0:
            return False, "解码失败"
        target = tmp
    try:
        if winsound is not None:
            winsound.PlaySound(target, winsound.SND_FILENAME | winsound.SND_ASYNC)
        elif sys.platform == "darwin":
            subprocess.Popen(["afplay", target])
        else:
            subprocess.Popen(["xdg-open", target])
        return True, tmp
    except Exception as exc:
        return False, str(exc)


def render_bank_clip(bank_id, out_path, sr=44100):
    """Render a procedural bank entry to WAV; returns (ok, detail)."""
    try:
        sys.path.insert(0, HERE)
        import procedural_bank as PB
        entry = next((e for e in PB.load_bank().get("entries", [])
                      if e.get("id") == bank_id), None)
        if entry is None:
            return False, "目录中没有该条目：" + bank_id
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        PB.render_wav(entry, out_path, sr=sr)
        return True, out_path
    except Exception as exc:
        return False, str(exc)


NO_LINE_START = "，。、；：！？）】》」』%…·.,;:!?)]}→←↔↑↓"
NO_LINE_END = "（【《「『([{"


def wrap_text(text, font, max_px):
    """Greedy wrap measured with a real font.

    Tk only breaks at ASCII spaces, which shreds CJK sentences containing a
    number or a Latin word. This breaks between CJK glyphs, keeps Latin words
    whole, and applies basic 避头尾 rules so punctuation never starts a line.
    """
    if not text:
        return ""
    measure = font.measure
    lines, cur = [], ""
    for token in re.findall(r"[A-Za-z0-9_\-./+@#:%]+|\s+|.", text):
        if not token.strip() and token.isspace():
            token = " "
        if measure(cur + token) <= max_px or not cur:
            cur += token
            continue
        if token[0] in NO_LINE_START:
            # Glue the punctuation onto the current line, then break.
            cur += token
            lines.append(cur)
            cur = ""
            continue
        trimmed = cur.rstrip()
        while trimmed and trimmed[-1] in NO_LINE_END:
            trimmed = trimmed[:-1]
        if trimmed != cur:
            carry = cur[len(trimmed):]
            lines.append(trimmed)
            cur = carry + token.lstrip()
        else:
            lines.append(cur.rstrip())
            cur = token.lstrip()
    if cur.strip():
        lines.append(cur.rstrip())
    return "\n".join(lines)


def fmt_dur(seconds):
    if not seconds:
        return "—"
    if seconds < 1:
        return "%d ms" % round(seconds * 1000)
    return "%.2f s" % seconds


# ---------------------------------------------------------------------------
# drawing primitives
# ---------------------------------------------------------------------------
def round_rect(cv, x1, y1, x2, y2, r, **kw):
    """Rounded rectangle as a smoothed polygon (works on every Tk build)."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return cv.create_polygon(pts, smooth=True, **kw)


class Card(tk.Frame):
    """Flat card with rounded corners; put children into `.body`.

    `body` is packed (not placed) so the card sizes to its content by default.
    Pass `height`/`width` plus `pack_propagate(False)` for fixed-size cards.
    """

    def __init__(self, master, bg=None, outer=None, radius=14, pad=16,
                 border=None, **kw):
        outer = outer or C["app"]
        super().__init__(master, bg=outer, **kw)
        self._bg = bg or C["surface"]
        self._outer = outer
        self._radius = radius
        self._border = border
        self._cv = tk.Canvas(self, bg=outer, highlightthickness=0, bd=0)
        self._cv.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=self._bg)
        self.body.pack(fill="both", expand=True, padx=pad, pady=pad)
        self.bind("<Configure>", self._draw)

    def set_bg(self, color):
        self._bg = color
        self._recolor(self.body, color)
        self._draw()

    def set_selected(self, flag):
        """Highlight the card with a primary outline when it is the active one."""
        self._selected = bool(flag)
        self._accent = C["primary"] if flag else None
        self._draw()

    def _recolor(self, widget, color):
        """Repaint the card surface, leaving accent chips on their own colours."""
        accent = {C["primary_soft"], C["surface_alt"]}
        try:
            if isinstance(widget, (tk.Frame, tk.Label)) and \
                    str(widget.cget("bg")) not in accent:
                widget.config(bg=color)
        except Exception:
            pass
        for child in widget.winfo_children():
            if isinstance(child, (tk.Text, tk.Canvas)):
                continue
            self._recolor(child, color)

    def _draw(self, _event=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        self._cv.delete("all")
        accent = getattr(self, "_accent", None)
        kw = {"fill": self._bg, "outline": accent or "", "width": 2 if accent else 0}
        if self._border and not accent:
            kw = {"fill": self._bg, "outline": self._border, "width": 1}
        round_rect(self._cv, 2, 2, w - 2, h - 2, self._radius, **kw)
        # The canvas is created before `body`, so it already sits behind the
        # content; nothing to re-stack here.
        return


class PillButton(tk.Canvas):
    """Rounded button drawn on a canvas with hover state."""

    VARIANTS = {
        "primary": (C["primary"], C["primary_hover"], "#FFFFFF", ""),
        "soft": (C["primary_soft"], "#DFE7FD", C["primary"], ""),
        "ghost": (C["surface"], C["surface_alt"], C["text2"], C["border"]),
    }

    def __init__(self, master, text, command=None, kind="primary",
                 height=34, padx=18, font=None, outer=None):
        self._font = font or F_BODY_B
        outer = outer or C["surface"]
        fnt = tkfont.Font(family=self._font[0], size=self._font[1],
                          weight="bold" if "bold" in self._font else "normal")
        width = fnt.measure(text) + padx * 2
        super().__init__(master, width=width, height=height, bg=outer,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._command = command
        self._kind = kind
        self._font_obj = fnt
        self._hover = False
        self._enabled = True
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._draw()

    def _palette(self):
        bg, hover, fg, border = self.VARIANTS.get(self._kind,
                                                  self.VARIANTS["primary"])
        return (hover if self._hover else bg), fg, border

    def _draw(self):
        self.delete("all")
        w = int(self["width"])
        h = int(self["height"])
        bg, fg, border = self._palette()
        if not self._enabled:
            bg, fg = C["surface_alt"], C["muted"]
        round_rect(self, 1, 1, w - 1, h - 1, min(10, h // 2),
                   fill=bg, outline=border or bg)
        self.create_text(w // 2, h // 2, text=self._text, fill=fg,
                         font=self._font)

    def _on_enter(self, _e):
        self._hover = True
        self._draw()

    def _on_leave(self, _e):
        self._hover = False
        self._draw()

    def _on_click(self, _e):
        if self._enabled and self._command:
            self._command()

    def set_enabled(self, flag):
        self._enabled = bool(flag)
        self.config(cursor="hand2" if self._enabled else "arrow")
        self._draw()


class Chip(tk.Label):
    """Small rounded-ish status pill (flat label with soft background)."""

    def __init__(self, master, text, fg=None, bg=None, font=None, outer=None):
        super().__init__(master, text=text, bg=bg or C["surface_alt"],
                         fg=fg or C["text2"], font=font or F_SMALL,
                         padx=9, pady=3, bd=0, highlightthickness=0)
        self._outer = outer


class ScrollFrame(tk.Frame):
    """Vertically scrollable area; add children to `.inner`."""

    def __init__(self, master, bg=None, outer=None, **kw):
        bg = bg or C["surface"]
        super().__init__(master, bg=bg, **kw)
        self._canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self._vsb = ttk.Scrollbar(self, orient="vertical",
                                  command=self._canvas.yview,
                                  style="Slim.Vertical.TScrollbar")
        self._canvas.configure(yscrollcommand=self._vsb.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._vsb.pack(side="right", fill="y")
        self.inner = tk.Frame(self._canvas, bg=bg)
        self._win = self._canvas.create_window((0, 0), window=self.inner,
                                               anchor="nw")
        self.inner.bind("<Configure>", self._on_inner)
        self._canvas.bind("<Configure>", self._on_canvas)
        self.bind("<Enter>", self._bind_wheel)
        self.bind("<Leave>", self._unbind_wheel)

    def _on_inner(self, _e=None):
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas(self, event):
        self._canvas.itemconfigure(self._win, width=event.width)

    def _bind_wheel(self, _e=None):
        self._canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _e=None):
        self._canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event):
        if self._canvas.bbox("all") and \
                self._canvas.bbox("all")[3] > self._canvas.winfo_height():
            self._canvas.yview_scroll(int(-event.delta / 120), "units")

    def to_top(self):
        self._canvas.yview_moveto(0.0)


class NavItem(tk.Canvas):
    """Sidebar entry with an active pill."""

    def __init__(self, master, label, badge, command, outer=None):
        super().__init__(master, height=44, bg=C["rail"],
                         highlightthickness=0, bd=0, cursor="hand2")
        self._label = label
        self._badge = badge
        self._command = command
        self._active = False
        self._hover = False
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", lambda _e: self._command())
        self.bind("<Configure>", lambda _e: self._draw())

    def _set_hover(self, flag):
        self._hover = flag
        self._draw()

    def set_active(self, flag):
        self._active = flag
        if flag:
            self._hover = False
        self._draw()

    def _draw(self):
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 10:
            return
        if self._active:
            round_rect(self, 10, 3, w - 10, h - 3, 9, fill="#1D2740", outline="")
            self.create_rectangle(0, 12, 3, h - 12, fill=C["primary"], outline="")
        elif self._hover:
            round_rect(self, 10, 3, w - 10, h - 3, 9, fill=C["rail_hover"], outline="")
        fg = C["rail_active"] if self._active else C["rail_text"]
        self.create_text(26, h // 2, text=self._label, anchor="w", fill=fg,
                         font=F_BODY_B if self._active else F_BODY)
        if self._badge:
            self.create_text(w - 22, h // 2, text=str(self._badge), anchor="e",
                             fill=C["primary"] if self._active else "#5D6A85",
                             font=F_SMALL)


# ---------------------------------------------------------------------------
# waveform
# ---------------------------------------------------------------------------
class WaveCanvas(tk.Canvas):
    def __init__(self, master, **kw):
        super().__init__(master, bg=C["surface_alt"], highlightthickness=0,
                         bd=0, **kw)
        self.samples = []
        self.sr = 0
        self.peak = 0.0
        self.rms = 0.0
        self.placeholder = "选择一条音效查看波形"
        self.bind("<Configure>", lambda _e: self.redraw())

    def set_audio(self, path, ffmpeg):
        self.samples, self.sr = decode_pcm(path, ffmpeg)
        if self.samples:
            self.peak = max(abs(v) for v in self.samples)
            self.rms = (sum(v * v for v in self.samples) / len(self.samples)) ** 0.5
        else:
            self.peak = self.rms = 0.0
        self.redraw()

    def clear(self, placeholder=None):
        self.samples = []
        self.sr = 0
        self.peak = self.rms = 0.0
        if placeholder:
            self.placeholder = placeholder
        self.redraw()

    def _blend(self, t):
        a = tuple(int(C["wave"][i:i + 2], 16) for i in (1, 3, 5))
        b = tuple(int(C["wave_hi"][i:i + 2], 16) for i in (1, 3, 5))
        return "#%02X%02X%02X" % tuple(
            int(a[i] + (b[i] - a[i]) * max(0.0, min(1.0, t))) for i in range(3))

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10:
            return
        round_rect(self, 0, 0, w, h, 10, fill=C["surface_alt"], outline="")
        pad_y = 12
        mid = h / 2
        inner_h = (h - 2 * pad_y) / 2
        for frac in (0.25, 0.5, 0.75):
            y = h * frac
            self.create_line(0, y, w, y, fill=C["grid"],
                             dash=(2, 5) if frac != 0.5 else ())
        n = len(self.samples)
        if not n:
            self.create_text(w / 2, mid, text=self.placeholder,
                             fill=C["muted"], font=F_BODY)
            return
        step = max(1, n // max(1, int(w)))
        cols = []
        for i in range(0, n, step):
            chunk = self.samples[i:i + step]
            if not chunk:
                continue
            cols.append((max(chunk), min(chunk)))
        if not cols:
            return
        bar = max(1, int(w) // len(cols))
        gap = 1 if bar >= 3 else 0
        scale = 1.0 / max(self.peak, 1e-6) * 0.94
        for idx, (hi, lo) in enumerate(cols):
            x = idx * bar + bar / 2
            amp = max(abs(hi), abs(lo))
            color = self._blend(min(1.0, amp / max(self.peak, 1e-6)))
            y1 = mid - hi * scale * inner_h
            y2 = mid - lo * scale * inner_h
            self.create_line(x, y1, x, max(y2, y1 + 1), fill=color,
                             width=max(1, bar - gap))
        # time ruler
        dur = n / self.sr if self.sr else 0
        if dur:
            for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
                tx = min(max(4, w * frac), w - 4)
                anchor = "w" if frac == 0 else ("e" if frac == 1 else "center")
                self.create_text(tx, h - 7, text="%.2fs" % (dur * frac),
                                 fill=C["muted"], font=("Segoe UI", 8),
                                 anchor=anchor)


# ---------------------------------------------------------------------------
# ad controller
# ---------------------------------------------------------------------------
class AdController:
    """Data-driven ad slots. Reads references/ads.json at startup."""

    def __init__(self, app, config):
        self.app = app
        self.config = config or {}
        self.banner_cfg = self.config.get("banner", {})
        self.preroll_cfg = self.config.get("preroll", {})
        self._tmp_files = []

    def build_banner(self, parent):
        cfg = self.banner_cfg
        enabled = bool(cfg.get("enabled"))
        height = int(cfg.get("height", 64))
        ad = cfg.get("ad", {}) or {}
        bg = ad.get("bg") or ("#FFF8E8" if enabled else C["surface_alt"])
        fg = ad.get("fg") or ("#8A6D1F" if enabled else C["muted"])
        outer = tk.Frame(parent, bg=bg, height=height)
        outer.pack(fill="x", side="top")
        outer.pack_propagate(False)
        bar = tk.Frame(outer, bg=bg)
        bar.pack(fill="both", expand=True, padx=16, pady=8)

        img_path, tmp = resolve_asset(ad.get("image", ""))
        if tmp:
            self._tmp_files.append(tmp)
        if img_path:
            try:
                photo = tk.PhotoImage(file=img_path)
                lbl = tk.Label(bar, image=photo, bg=bg,
                               cursor="hand2" if ad.get("link") else "")
                lbl.image = photo
                lbl.pack(side="left", padx=(0, 14))
            except Exception:
                pass

        badge = "LIVE" if enabled else "OFF"
        tk.Label(bar, text=badge, bg=bg, fg=fg, font=("Segoe UI", 8, "bold"),
                 padx=6, pady=1).pack(side="right", padx=(10, 0))
        tk.Label(bar, text="广告位", bg=bg, fg=fg, font=F_SMALL).pack(side="right")

        text_frame = tk.Frame(bar, bg=bg)
        text_frame.pack(side="left", fill="both", expand=True)
        title = ad.get("title") or ("广告位 / Ad Slot" if enabled else "广告位已关闭")
        subtitle = ad.get("subtitle") or \
            "在 references/ads.json 中设置 banner.enabled=true 上线"
        tk.Label(text_frame, text=title, bg=bg, fg=fg, font=F_BODY_B,
                 anchor="w").pack(fill="x")
        tk.Label(text_frame, text=subtitle, bg=bg, fg=fg, font=F_SMALL,
                 anchor="w", justify="left").pack(fill="x")
        if ad.get("link"):
            for widget in (bar, text_frame, outer):
                widget.bind("<Button-1>", lambda _e, u=ad["link"]: webbrowser.open(u))
        return outer

    def maybe_preroll(self, path, done):
        """Show pre-roll ad (if enabled) then call done()."""
        cfg = self.preroll_cfg
        if not cfg.get("enabled"):
            done()
            return
        ad = cfg.get("ad", {}) or {}
        duration = max(1, int(cfg.get("duration_sec", 5)))
        skippable_after = max(0, min(duration, int(cfg.get("skippable_after_sec", 3))))
        bg = ad.get("bg") or "#101725"
        fg = ad.get("fg") or "#FFFFFF"
        top = tk.Toplevel(self.app)
        top.title(cfg.get("slot_id", "pre-roll"))
        top.configure(bg=bg)
        w, h = 520, 300
        try:
            px = self.app.winfo_x() + (self.app.winfo_width() - w) // 2
            py = self.app.winfo_y() + (self.app.winfo_height() - h) // 2
            top.geometry("%dx%d+%d+%d" % (w, h, max(0, px), max(0, py)))
        except Exception:
            top.geometry("%dx%d" % (w, h))
        top.transient(self.app)
        top.resizable(False, False)
        top.lift()
        top.attributes("-topmost", True)
        tk.Label(top, text=ad.get("title") or "贴片广告 / Pre-roll", bg=bg, fg=fg,
                 font=F_H2).pack(pady=(24, 6))
        tk.Label(top, text=ad.get("subtitle") or "即将播放音效…", bg=bg, fg=fg,
                 font=F_BODY).pack()
        img_path, tmp = resolve_asset(ad.get("image", ""))
        if tmp:
            self._tmp_files.append(tmp)
        if img_path:
            try:
                photo = tk.PhotoImage(file=img_path)
                lbl = tk.Label(top, image=photo, bg=bg)
                lbl.image = photo
                lbl.pack(pady=10)
                if ad.get("link"):
                    lbl.bind("<Button-1>", lambda _e, u=ad["link"]: webbrowser.open(u))
            except Exception:
                pass
        count = tk.Label(top, text="%d 秒后可跳过" % skippable_after, bg=bg, fg=fg,
                         font=F_SMALL)
        count.pack(pady=12)
        btn = PillButton(top, "跳过", kind="ghost", outer=bg, height=32)
        btn.pack(pady=(0, 18))

        state = {"t": 0, "closed": False}

        def finish():
            if state["closed"]:
                return
            state["closed"] = True
            try:
                top.attributes("-topmost", False)
            except Exception:
                pass
            top.destroy()
            done()

        def tick():
            if state["closed"]:
                return
            t = state["t"]
            if t >= skippable_after and not btn._enabled:
                btn.set_enabled(True)
            if t >= duration:
                finish()
                return
            count.config(text="%d 秒后可跳过" % max(0, skippable_after - t))
            state["t"] += 1
            top.after(1000, tick)

        btn._command = finish
        btn.set_enabled(False)
        top.protocol("WM_DELETE_WINDOW", finish)
        top.after(1000, tick)


# ---------------------------------------------------------------------------
# main app
# ---------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self, tab=None, select=None):
        super().__init__()
        self.title("Sound Effect Resolver · 音效控制台")
        self.geometry(self._centered_geometry(1220, 820))
        self.minsize(1040, 700)
        self.configure(bg=C["app"])
        self.catalog = load_json(CATALOG_PATH, {})
        self.ads = AdController(self, load_json(ADS_PATH, {}))
        self.ffmpeg = find_ffmpeg()
        self._play_tmp = None
        self._playing = None
        self._nav = {}
        self._active_tab = None
        self._cmd_seq = self._read_cmd_seq()
        self._state_written = False
        # Measured fonts for manual line breaking (Tk wraps at ASCII spaces only).
        self._wrap_font = tkfont.Font(family=FAMILY, size=10)
        self._card_font = tkfont.Font(family=FAMILY, size=9)

        self._init_style()
        self._build_layout()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(60, lambda: self.apply_request({"tab": tab, "select": select}))
        self.after(700, self._poll_cmd)

    # -- window chrome ------------------------------------------------------
    def _centered_geometry(self, w, h):
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        # Leave room for the taskbar/dock and window chrome at any DPI.
        w, h = min(w, sw - 80), min(h, sh - 140)
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 20)
        return "%dx%d+%d+%d" % (w, h, x, y)

    def _init_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Sfx.Treeview", background=C["surface"],
                        fieldbackground=C["surface"], foreground=C["text"],
                        rowheight=30, borderwidth=0, font=F_BODY)
        style.layout("Sfx.Treeview",
                     [("Sfx.Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Sfx.Treeview.Heading", background=C["surface_alt"],
                        foreground=C["muted"], relief="flat", borderwidth=0,
                        font=F_SMALL_B, padding=(6, 6))
        style.map("Sfx.Treeview.Heading",
                  background=[("active", C["surface_alt"])])
        style.map("Sfx.Treeview",
                  background=[("selected", C["primary"])],
                  foreground=[("selected", "#FFFFFF")])
        style.configure("Slim.Vertical.TScrollbar", background=C["border"],
                        troughcolor=C["surface"], bordercolor=C["surface"],
                        arrowcolor=C["muted"], arrowsize=10, width=9)
        style.configure("Sfx.TEntry", fieldbackground=C["surface_alt"],
                        bordercolor=C["border"], lightcolor=C["border"],
                        darkcolor=C["border"], padding=7, relief="flat")
        style.map("Sfx.TEntry", bordercolor=[("focus", C["primary"])])
        style.configure("Sfx.TCombobox", fieldbackground=C["surface_alt"],
                        background=C["surface_alt"], bordercolor=C["border"],
                        arrowcolor=C["text2"], padding=5)

    def _build_layout(self):
        self._build_rail()
        main = tk.Frame(self, bg=C["app"])
        main.pack(side="left", fill="both", expand=True)
        self._build_header(main)
        self.ads.build_banner(main)
        self.content = tk.Frame(main, bg=C["app"])
        self.content.pack(fill="both", expand=True, padx=18, pady=(12, 6))
        self._build_status(main)

        self.views = {}
        self.views["overview"] = self._build_overview()
        self.views["library"] = self._build_library()
        self.views["specs"] = self._build_specs()
        self.views["system"] = self._build_system()

    # -- sidebar ------------------------------------------------------------
    def _build_rail(self):
        rail = tk.Frame(self, bg=C["rail"], width=178)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)

        brand = tk.Frame(rail, bg=C["rail"], height=86)
        brand.pack(fill="x")
        brand.pack_propagate(False)
        tk.Label(brand, text="SFX", bg=C["rail"], fg="#FFFFFF",
                 font=("Segoe UI", 17, "bold")).pack(anchor="w", padx=20,
                                                     pady=(20, 0))
        tk.Label(brand, text="SOUND CONSOLE", bg=C["rail"], fg="#5D6A85",
                 font=("Segoe UI", 7)).pack(anchor="w", padx=20)

        nav = tk.Frame(rail, bg=C["rail"])
        nav.pack(fill="x", pady=(6, 0))
        counts = self._counts()
        for key in TABS:
            item = NavItem(nav, TAB_LABELS[key], counts.get(key, ""),
                           lambda k=key: self.show_tab(k))
            item.pack(fill="x", padx=6, pady=2)
            self._nav[key] = item

        foot = tk.Frame(rail, bg=C["rail"])
        foot.pack(side="bottom", fill="x", pady=16)
        tk.Frame(foot, bg="#1B2438", height=1).pack(fill="x", padx=16, pady=(0, 12))
        tk.Label(foot, text="MIT License", bg=C["rail"], fg="#4C5872",
                 font=F_SMALL).pack(anchor="w", padx=20)
        tk.Label(foot, text="v1.0 · offline first", bg=C["rail"], fg="#4C5872",
                 font=F_SMALL).pack(anchor="w", padx=20)

    def _counts(self):
        lib = 0
        idx = load_json(LIB_INDEX, {})
        lib += len(idx.get("sounds", []))
        lib += len(load_json(BANK_INDEX, {}).get("entries", []))
        specs = 0
        for _d, _s, files in os.walk(SPECS_DIR):
            specs += sum(1 for f in files if f.lower().endswith(AUDIO_EXT))
        return {"overview": len(self.catalog.get("domains", [])),
                "library": lib, "specs": specs, "system": ""}

    # -- header / status ----------------------------------------------------
    def _build_header(self, parent):
        bar = tk.Frame(parent, bg=C["app"], height=76)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        left = tk.Frame(bar, bg=C["app"])
        left.pack(side="left", fill="y", padx=(20, 0))
        self.header_title = tk.Label(left, text="功能总览", bg=C["app"],
                                     fg=C["text"], font=F_H1, anchor="w")
        self.header_title.pack(anchor="w", pady=(14, 0))
        self.header_sub = tk.Label(left, text="", bg=C["app"], fg=C["muted"],
                                   font=F_SMALL, anchor="w")
        self.header_sub.pack(anchor="w")

        right = tk.Frame(bar, bg=C["app"])
        right.pack(side="right", fill="y", padx=(0, 20))
        stats = self.catalog.get("stats", {})
        chips = tk.Frame(right, bg=C["app"])
        chips.pack(side="left", pady=(26, 0))
        for text in ("%d MCP 工具" % stats.get("mcp_tools", 0),
                     "%d CLI 路由" % stats.get("cli_routes", 0),
                     "%d 回归" % stats.get("regression_checks", 0)):
            Chip(chips, text, outer=C["app"]).pack(side="left", padx=(0, 6))
        PillButton(right, "刷新", self.refresh, kind="ghost", outer=C["app"],
                   height=32).pack(side="left", padx=(10, 0), pady=(24, 0))

    def _build_status(self, parent):
        bar = tk.Frame(parent, bg=C["app"], height=30)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self.status = tk.Label(bar, text="就绪", bg=C["app"], fg=C["muted"],
                               font=F_SMALL, anchor="w")
        self.status.pack(side="left", padx=20)
        self.status_right = tk.Label(bar, text="", bg=C["app"], fg=C["muted"],
                                     font=F_SMALL, anchor="e")
        self.status_right.pack(side="right", padx=20)

    def set_status(self, text):
        if hasattr(self, "status"):
            self.status.config(text=text)
            self.status_right.config(text=time.strftime("%H:%M:%S"))

    # -- tab switching ------------------------------------------------------
    def show_tab(self, key):
        if key not in self.views:
            return
        for name, view in self.views.items():
            if name == key:
                view.pack(fill="both", expand=True)
            else:
                view.pack_forget()
        for name, item in self._nav.items():
            item.set_active(name == key)
        self._active_tab = key
        self.header_title.config(text=TAB_LABELS[key])
        subs = {
            "overview": "10 个功能域 · 库优先 / 生成兜底 / 全程可测量",
            "library": "真实音效资产与程序化设计目录，可搜索、试听",
            "specs": "specs_output/ 下的合成与交付产物",
            "system": "规模、依赖、自检命令与广告位状态",
        }
        self.header_sub.config(text=subs.get(key, ""))

    # -- overview -----------------------------------------------------------
    def _build_overview(self):
        view = tk.Frame(self.content, bg=C["app"])
        stats = self.catalog.get("stats", {})
        kpis = tk.Frame(view, bg=C["app"])
        kpis.pack(fill="x")
        items = [
            ("MCP 工具", stats.get("mcp_tools", 0), "Agent 可直接调用"),
            ("CLI 路由", stats.get("cli_routes", 0), "中英文意图匹配"),
            ("回归检查", stats.get("regression_checks", 0), "全链路冒烟"),
            ("程序化设计", stats.get("procedural_designs", 0), "纯代码资产"),
        ]
        for i, (label, value, hint) in enumerate(items):
            card = Card(kpis, outer=C["app"], radius=14, pad=12, height=118)
            card.pack(side="left", fill="both", expand=True,
                      padx=(0 if i == 0 else 10, 0))
            card.pack_propagate(False)
            tk.Label(card.body, text=str(value), bg=C["surface"],
                     fg=C["primary"], font=F_NUM, anchor="w").pack(anchor="w")
            tk.Label(card.body, text=label, bg=C["surface"], fg=C["text"],
                     font=F_BODY_B, anchor="w").pack(anchor="w")
            tk.Label(card.body, text=hint, bg=C["surface"], fg=C["muted"],
                     font=F_SMALL, anchor="w").pack(anchor="w")

        body = tk.Frame(view, bg=C["app"])
        body.pack(fill="both", expand=True, pady=(12, 0))

        left = tk.Frame(body, bg=C["app"])
        left.pack(side="left", fill="both", expand=True)
        head = tk.Frame(left, bg=C["app"])
        head.pack(fill="x", pady=(0, 8))
        tk.Label(head, text="功能域", bg=C["app"], fg=C["text"], font=F_H3,
                 anchor="w").pack(side="left")
        tk.Label(head, text="点击查看亮点与脚本", bg=C["app"], fg=C["muted"],
                 font=F_SMALL, anchor="w").pack(side="left", padx=8)
        scroller = ScrollFrame(left, bg=C["app"], outer=C["app"])
        scroller.pack(fill="both", expand=True)
        grid = tk.Frame(scroller.inner, bg=C["app"])
        grid.pack(fill="both", expand=True, padx=(0, 8))
        grid.columnconfigure(0, weight=1, uniform="dom")
        grid.columnconfigure(1, weight=1, uniform="dom")

        self._domain_cards = {}
        for i, dom in enumerate(self.catalog.get("domains", [])):
            card = self._domain_card(grid, dom, i)
            card.grid(row=i // 2, column=i % 2, sticky="nsew",
                      padx=(0, 10) if i % 2 == 0 else 0, pady=(0, 10))
            self._domain_cards[dom["id"]] = card

        self.detail = Card(body, outer=C["app"], radius=14, pad=18, width=400)
        self.detail.pack(side="left", fill="y", padx=(12, 0))
        self.detail.pack_propagate(False)
        self.detail_title = tk.Label(self.detail.body, text="选择一个功能域",
                                     bg=C["surface"], fg=C["text"], font=F_H2,
                                     anchor="w", justify="left", wraplength=340)
        self.detail_title.pack(fill="x")
        self.detail_badge = Chip(self.detail.body, "", bg=C["primary_soft"],
                                 fg=C["primary"], outer=C["surface"])
        self.detail_badge.pack(anchor="w", pady=(8, 0))
        self.detail_scroll = ScrollFrame(self.detail.body, bg=C["surface"],
                                         outer=C["surface"])
        self.detail_scroll.pack(fill="both", expand=True, pady=(10, 0))
        self.detail_summary = tk.Label(self.detail_scroll.inner, text="",
                                       bg=C["surface"], fg=C["text2"],
                                       font=F_BODY, anchor="w", justify="left",
                                       wraplength=330)
        self.detail_summary.pack(fill="x")
        self.detail_high_head = tk.Label(self.detail_scroll.inner, text="亮点",
                                         bg=C["surface"], fg=C["muted"],
                                         font=F_SMALL_B, anchor="w")
        self.detail_high_head.pack(anchor="w", pady=(16, 6))
        self.detail_high_box = tk.Frame(self.detail_scroll.inner, bg=C["surface"])
        self.detail_high_box.pack(fill="x")
        self.detail_scripts_head = tk.Label(self.detail_scroll.inner,
                                            text="相关脚本", bg=C["surface"],
                                            fg=C["muted"], font=F_SMALL_B,
                                            anchor="w")
        self.detail_scripts_head.pack(anchor="w", pady=(16, 6))
        self.detail_scripts = tk.Label(self.detail_scroll.inner, text="",
                                       bg=C["surface_alt"], fg=C["text2"],
                                       font=("Consolas", 9), anchor="w",
                                       justify="left", wraplength=310,
                                       padx=10, pady=8)
        self.detail_scripts.pack(fill="x")

        domains = self.catalog.get("domains", [])
        if domains:
            self.after(80, lambda: self._select_domain(domains[0]["id"]))
        return view

    def _domain_card(self, parent, dom, index):
        card = Card(parent, outer=C["app"], radius=14, pad=14, border=C["border"])
        card.configure(cursor="hand2")
        head = tk.Frame(card.body, bg=C["surface"])
        head.pack(fill="x")
        tk.Label(head, text="%02d" % (index + 1), bg=C["primary_soft"],
                 fg=C["primary"], font=("Segoe UI", 8, "bold"),
                 padx=5, pady=1).pack(side="left")
        tk.Label(head, text=dom.get("name", dom["id"]), bg=C["surface"],
                 fg=C["text"], font=F_BODY_B, anchor="w").pack(side="left", padx=8)
        tk.Label(head, text="%d 脚本" % len(dom.get("scripts", [])),
                 bg=C["surface"], fg=C["muted"], font=F_SMALL).pack(side="right")
        summary = dom.get("summary", "")
        tk.Label(card.body, text=wrap_text(summary, self._card_font, 240),
                 bg=C["surface"], fg=C["text2"], font=F_SMALL, anchor="w",
                 justify="left").pack(fill="x", pady=(8, 0))

        def enter(_e, c=card):
            if getattr(c, "_selected", False):
                return
            c.set_bg(C["surface_alt"])

        def leave(_e, c=card):
            if getattr(c, "_selected", False):
                return
            c.set_bg(C["surface"])

        def click(_e, d=dom):
            self._select_domain(d["id"])

        def bind_all(widget):
            widget.bind("<Enter>", enter)
            widget.bind("<Leave>", leave)
            widget.bind("<Button-1>", click)
            if isinstance(widget, (tk.Frame, tk.Label)):
                widget.configure(cursor="hand2")
            for child in widget.winfo_children():
                bind_all(child)

        bind_all(card)
        card._selected = False
        return card

    def _select_domain(self, dom_id):
        dom = next((d for d in self.catalog.get("domains", [])
                    if d["id"] == dom_id), None)
        if not dom:
            return
        for did, card in self._domain_cards.items():
            card.set_selected(did == dom_id)
            card.set_bg(C["surface_alt"] if did == dom_id else C["surface"])
        self.detail_title.config(text=dom.get("name", dom["id"]))
        self.detail_badge.config(text="%d 个脚本 · %d 条亮点" % (
            len(dom.get("scripts", [])), len(dom.get("highlights", []))))
        self.detail_summary.config(text=dom.get("summary", ""))
        for child in self.detail_high_box.winfo_children():
            child.destroy()
        for i, line in enumerate(dom.get("highlights", []), 1):
            tk.Label(self.detail_high_box,
                     text="%d. %s" % (i, wrap_text(line, self._wrap_font, 310)),
                     bg=C["surface"], fg=C["text2"], font=F_BODY, anchor="w",
                     justify="left").pack(fill="x", pady=3)
        scripts = dom.get("scripts", [])
        self.detail_scripts.config(
            text="\n".join(scripts) if scripts else "—")
        self.detail_scroll.to_top()
        self.set_status("功能域：" + dom.get("name", dom_id))

    # -- library ------------------------------------------------------------
    def _build_library(self):
        view = tk.Frame(self.content, bg=C["app"])
        left = Card(view, outer=C["app"], radius=14, pad=14, width=460)
        left.pack(side="left", fill="both")
        left.pack_propagate(False)

        head = tk.Frame(left.body, bg=C["surface"])
        head.pack(fill="x")
        tk.Label(head, text="音效资产", bg=C["surface"], fg=C["text"],
                 font=F_H3).pack(side="left")
        self.lib_count = tk.Label(head, text="", bg=C["surface"], fg=C["muted"],
                                  font=F_SMALL)
        self.lib_count.pack(side="right")

        search = tk.Frame(left.body, bg=C["surface"])
        search.pack(fill="x", pady=(10, 10))
        self.lib_search = tk.StringVar()
        entry = ttk.Entry(search, textvariable=self.lib_search, style="Sfx.TEntry",
                          font=F_BODY)
        entry.pack(fill="x", side="left", expand=True)
        entry.bind("<KeyRelease>", lambda _e: self._filter_library())
        PillButton(search, "搜索", self._filter_library, kind="soft",
                   height=32, padx=14).pack(side="left", padx=(6, 0))

        holder = tk.Frame(left.body, bg=C["surface"])
        holder.pack(fill="both", expand=True)
        self.lib_tree = ttk.Treeview(holder, columns=("name", "kind", "dur"),
                                     show="headings", selectmode="browse",
                                     style="Sfx.Treeview")
        self.lib_tree.heading("name", text="音效", anchor="w")
        self.lib_tree.heading("kind", text="来源", anchor="w")
        self.lib_tree.heading("dur", text="时长", anchor="e")
        self.lib_tree.column("name", width=250, anchor="w")
        self.lib_tree.column("kind", width=76, anchor="w")
        self.lib_tree.column("dur", width=70, anchor="e")
        vsb = ttk.Scrollbar(holder, orient="vertical", command=self.lib_tree.yview,
                            style="Slim.Vertical.TScrollbar")
        self.lib_tree.configure(yscrollcommand=vsb.set)
        self.lib_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.lib_tree.tag_configure("odd", background=C["surface_alt"])
        self.lib_tree.tag_configure("bank", foreground=C["text2"])
        self.lib_tree.bind("<<TreeviewSelect>>", self._on_library)
        self.lib_rows = []
        self._lib_visible = []

        right = Card(view, outer=C["app"], radius=14, pad=18)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.lib_title = tk.Label(right.body, text="未选择音效", bg=C["surface"],
                                  fg=C["text"], font=F_H2, anchor="w")
        self.lib_title.pack(fill="x")
        self.lib_chips = tk.Frame(right.body, bg=C["surface"])
        self.lib_chips.pack(fill="x", pady=(8, 0))
        self.lib_meta = tk.Label(right.body, text="从左侧列表选择一条音效查看波形与元数据",
                                 bg=C["surface"], fg=C["text2"], font=F_BODY,
                                 anchor="w", justify="left", wraplength=560)
        self.lib_meta.pack(fill="x", pady=(8, 10))
        self.lib_wave = WaveCanvas(right.body, height=190)
        self.lib_wave.pack(fill="x")
        ctrl = tk.Frame(right.body, bg=C["surface"])
        ctrl.pack(fill="x", pady=(12, 0))
        self.lib_play_btn = PillButton(ctrl, "▶  播放", self._play_library,
                                       kind="primary", height=36, padx=22)
        self.lib_play_btn.pack(side="left")
        PillButton(ctrl, "停止", self._stop, kind="ghost", height=36,
                   padx=16).pack(side="left", padx=8)
        self.lib_render_btn = PillButton(ctrl, "渲染并试听", self._render_library,
                                         kind="soft", height=36, padx=16)
        self.lib_render_btn.pack(side="left")
        self.lib_render_btn.set_enabled(False)
        self.lib_note = tk.Label(right.body, text="", bg=C["surface"],
                                 fg=C["muted"], font=F_SMALL, anchor="w",
                                 justify="left", wraplength=560)
        self.lib_note.pack(fill="x", pady=(10, 0))

        self._load_library_rows()
        return view

    def _load_library_rows(self):
        rows = []
        idx = load_json(LIB_INDEX, {})
        for e in idx.get("sounds", []):
            rows.append({
                "id": e.get("id", ""), "kind": "库", "dur": e.get("duration"),
                "file": os.path.join(SOUNDS_DIR, os.path.basename(e.get("file", ""))),
                "prompt": e.get("prompt", ""),
                "tags": " ".join(e.get("sceneTags", []) + e.get("keywords", [])),
                "license": e.get("license", ""), "source": e.get("source", ""),
            })
        bank = load_json(BANK_INDEX, {})
        for e in bank.get("entries", []):
            rows.append({
                "id": e.get("id", ""), "kind": "程序化",
                "dur": (e.get("duration_ms") or 0) / 1000.0,
                "file": "", "prompt": e.get("prompt", ""),
                "tags": " ".join(e.get("sceneTags", []) + e.get("keywords", [])),
                "license": e.get("license", ""), "source": e.get("recipe", ""),
            })
        self.lib_rows = rows
        self._filter_library()

    def _filter_library(self):
        q = self.lib_search.get().strip().lower()
        self.lib_tree.delete(*self.lib_tree.get_children())
        self._lib_visible = []
        for i, row in enumerate(self.lib_rows):
            blob = (row["id"] + " " + row["tags"] + " " + row["prompt"]).lower()
            if q and q not in blob:
                continue
            tags = ["odd"] if len(self._lib_visible) % 2 else []
            if row["kind"] != "库":
                tags.append("bank")
            self.lib_tree.insert("", "end", iid=str(i),
                                 values=(row["id"], row["kind"],
                                         fmt_dur(row["dur"])),
                                 tags=tuple(tags))
            self._lib_visible.append(i)
        self.lib_count.config(text="%d / %d 条" % (len(self._lib_visible),
                                                   len(self.lib_rows)))
        self.set_status("音效库：%d 条（含 %d 条程序化设计）" % (
            len(self.lib_rows), sum(1 for r in self.lib_rows if r["kind"] != "库")))

    def _on_library(self, _event=None):
        sel = self.lib_tree.selection()
        if not sel:
            return
        row = self.lib_rows[int(sel[0])]
        self._playing = row
        self.lib_title.config(text=row["id"])
        for child in self.lib_chips.winfo_children():
            child.destroy()
        Chip(self.lib_chips, row["kind"],
             bg=C["primary_soft"] if row["kind"] == "库" else C["surface_alt"],
             fg=C["primary"] if row["kind"] == "库" else C["text2"],
             outer=C["surface"]).pack(side="left", padx=(0, 6))
        if row["license"]:
            Chip(self.lib_chips, "许可 " + row["license"], outer=C["surface"]).pack(side="left")
        self.lib_meta.config(text="%s\n%s" % (row["prompt"] or "—",
                                              ("标签：" + row["tags"]) if row["tags"] else ""))
        if row["file"] and os.path.isfile(row["file"]):
            self.lib_wave.placeholder = "选择一条音效查看波形"
            self.lib_wave.set_audio(row["file"], self.ffmpeg)
            self.lib_note.config(text="来源：%s\n文件：%s" % (row["source"], row["file"]))
            self.lib_play_btn.set_enabled(True)
            self.lib_render_btn.set_enabled(False)
        else:
            self.lib_wave.clear("程序化目录条目 · 渲染后可查看波形")
            self.lib_note.config(
                text="程序化目录（纯代码资产，无实体文件）。\n"
                     "点「渲染并试听」即时渲染到临时目录，不会写入 library/。")
            self.lib_play_btn.set_enabled(False)
            self.lib_render_btn.set_enabled(True)

    def _render_library(self):
        """Render the selected procedural entry to a temp WAV and audition it."""
        row = self._playing
        if not row or row["kind"] == "库":
            return
        cache = os.path.join(tempfile.gettempdir(), "sfx_console_render")
        out = os.path.join(cache, "%s.wav" % row["id"])
        self.set_status("渲染中：%s …" % row["id"])
        self.update_idletasks()
        ok, detail = render_bank_clip(row["id"], out)
        if not ok:
            messagebox.showwarning("渲染失败", detail)
            self.set_status("渲染失败：" + row["id"])
            return
        self.lib_wave.set_audio(out, self.ffmpeg)
        self.lib_note.config(text="已渲染（临时文件，不写入 library/）：\n" + out)
        self._play_tmp = out
        self.set_status("已渲染：" + row["id"])
        self.ads.maybe_preroll(out, lambda: self._do_play(out))

    def _play_library(self):
        if not self._playing:
            messagebox.showinfo("提示", "请先选择一条音效")
            return
        row = self._playing
        if not row["file"] or not os.path.isfile(row["file"]):
            messagebox.showinfo("提示", "程序化目录条目需先渲染为 WAV 才可播放")
            return
        self.ads.maybe_preroll(row["file"], lambda: self._do_play(row["file"]))

    def _do_play(self, path):
        ok, info = play_audio(path, self.ffmpeg)
        if not ok:
            messagebox.showwarning("播放失败", info)
            return
        if info and info != path:
            self._play_tmp = info
        self.set_status("播放中：" + os.path.basename(path))

    def _stop(self):
        if winsound is not None:
            winsound.PlaySound(None, winsound.SND_PURGE)
        self.set_status("已停止")

    # -- specs --------------------------------------------------------------
    def _build_specs(self):
        view = tk.Frame(self.content, bg=C["app"])
        left = Card(view, outer=C["app"], radius=14, pad=14, width=460)
        left.pack(side="left", fill="both")
        left.pack_propagate(False)
        head = tk.Frame(left.body, bg=C["surface"])
        head.pack(fill="x", pady=(0, 8))
        tk.Label(head, text="生成产物", bg=C["surface"], fg=C["text"],
                 font=F_H3).pack(side="left")
        self.spec_count = tk.Label(head, text="", bg=C["surface"], fg=C["muted"],
                                   font=F_SMALL)
        self.spec_count.pack(side="right")
        tk.Label(left.body, text="specs_output/", bg=C["surface"], fg=C["muted"],
                 font=F_SMALL, anchor="w").pack(fill="x", pady=(0, 6))
        holder = tk.Frame(left.body, bg=C["surface"])
        holder.pack(fill="both", expand=True)
        self.spec_tree = ttk.Treeview(holder, show="tree", selectmode="browse",
                                      style="Sfx.Treeview")
        vsb = ttk.Scrollbar(holder, orient="vertical", command=self.spec_tree.yview,
                            style="Slim.Vertical.TScrollbar")
        self.spec_tree.configure(yscrollcommand=vsb.set)
        self.spec_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._load_specs()
        self.spec_tree.bind("<<TreeviewSelect>>", self._on_spec)

        right = Card(view, outer=C["app"], radius=14, pad=18)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.spec_title = tk.Label(right.body, text="未选择产物", bg=C["surface"],
                                   fg=C["text"], font=F_H2, anchor="w")
        self.spec_title.pack(fill="x")
        self.spec_chips = tk.Frame(right.body, bg=C["surface"])
        self.spec_chips.pack(fill="x", pady=(8, 0))
        self.spec_meta = tk.Label(right.body, text="从左侧目录树选择音频文件",
                                  bg=C["surface"], fg=C["text2"], font=F_BODY,
                                  anchor="w", justify="left", wraplength=560)
        self.spec_meta.pack(fill="x", pady=(8, 10))
        self.spec_wave = WaveCanvas(right.body, height=200)
        self.spec_wave.pack(fill="x")
        ctrl = tk.Frame(right.body, bg=C["surface"])
        ctrl.pack(fill="x", pady=(12, 0))
        self.spec_play_btn = PillButton(ctrl, "▶  播放", self._play_spec,
                                        kind="primary", height=36, padx=22)
        self.spec_play_btn.pack(side="left")
        PillButton(ctrl, "停止", self._stop, kind="ghost", height=36,
                   padx=16).pack(side="left", padx=8)
        PillButton(ctrl, "打开所在文件夹", self._open_spec_folder, kind="ghost",
                   height=36, padx=14).pack(side="left")
        self.spec_note = tk.Label(right.body, text="", bg=C["surface"],
                                  fg=C["muted"], font=F_SMALL, anchor="w",
                                  justify="left", wraplength=560)
        self.spec_note.pack(fill="x", pady=(10, 0))
        self.spec_play_btn.set_enabled(False)
        return view

    def _load_specs(self):
        self.spec_tree.delete(*self.spec_tree.get_children())
        self.spec_paths = {}
        count = 0
        if not os.path.isdir(SPECS_DIR):
            return
        for dirpath, _dirs, files in os.walk(SPECS_DIR):
            for fn in sorted(files):
                if not fn.lower().endswith(AUDIO_EXT):
                    continue
                path = os.path.join(dirpath, fn)
                rel = os.path.relpath(path, SPECS_DIR)
                iid = rel.replace("\\", "/")
                parent = os.path.dirname(iid)
                if parent:
                    node_parent = ""
                    acc = ""
                    for part in parent.split("/"):
                        acc = (acc + "/" + part) if acc else part
                        if not self.spec_tree.exists(acc):
                            self.spec_tree.insert(node_parent, "end", iid=acc,
                                                  text="  " + part, open=True)
                        node_parent = acc
                self.spec_tree.insert(parent or "", "end", iid=iid, text="  " + fn)
                self.spec_paths[iid] = path
                count += 1
        if hasattr(self, "spec_count"):
            self.spec_count.config(text="%d 个音频" % count)

    def _on_spec(self, _event=None):
        sel = self.spec_tree.selection()
        if not sel or sel[0] not in self.spec_paths:
            return
        path = self.spec_paths[sel[0]]
        self._spec_path = path
        size = os.path.getsize(path)
        self.spec_title.config(text=os.path.basename(path))
        for child in self.spec_chips.winfo_children():
            child.destroy()
        Chip(self.spec_chips, os.path.splitext(path)[1].lstrip(".").upper(),
             bg=C["primary_soft"], fg=C["primary"], outer=C["surface"]).pack(side="left")
        Chip(self.spec_chips, "%.1f KB" % (size / 1024.0),
             outer=C["surface"]).pack(side="left", padx=6)
        self.spec_meta.config(text=os.path.relpath(path, ROOT))
        self.spec_wave.set_audio(path, self.ffmpeg)
        self.spec_play_btn.set_enabled(True)
        dur = (len(self.spec_wave.samples) / self.spec_wave.sr
               if self.spec_wave.sr else 0)
        self.spec_note.config(text="时长 %s · 峰值 %.2f dBFS" % (
            fmt_dur(dur),
            20 * math.log10(self.spec_wave.peak)
            if self.spec_wave.peak > 0 else -99))
        self.set_status("产物：" + os.path.basename(path))

    def _play_spec(self):
        if not getattr(self, "_spec_path", None):
            messagebox.showinfo("提示", "请先选择一个产物文件")
            return
        self.ads.maybe_preroll(self._spec_path, lambda: self._do_play(self._spec_path))

    def _open_spec_folder(self):
        path = getattr(self, "_spec_path", None)
        if not path:
            return
        folder = os.path.dirname(path)
        if sys.platform == "win32":
            os.startfile(folder)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    # -- system -------------------------------------------------------------
    def _build_system(self):
        view = tk.Frame(self.content, bg=C["app"])
        card = Card(view, outer=C["app"], radius=14, pad=18)
        card.pack(fill="both", expand=True)
        head = tk.Frame(card.body, bg=C["surface"])
        head.pack(fill="x")
        tk.Label(head, text="系统信息", bg=C["surface"], fg=C["text"],
                 font=F_H3).pack(side="left")
        PillButton(head, "重新探测", self._refresh_system, kind="soft",
                   height=30, padx=14).pack(side="right")
        PillButton(head, "运行一致性自检", self._run_check, kind="soft",
                   height=30, padx=14).pack(side="right", padx=8)
        self.sys_text = tk.Text(card.body, bg=C["surface_alt"], fg=C["text2"],
                                font=("Consolas", 10), relief="flat", wrap="word",
                                bd=0, highlightthickness=0, padx=14, pady=12,
                                spacing1=1, spacing3=3)
        sys_vsb = ttk.Scrollbar(card.body, orient="vertical",
                                command=self.sys_text.yview,
                                style="Slim.Vertical.TScrollbar")
        self.sys_text.configure(yscrollcommand=sys_vsb.set)
        self.sys_text.pack(side="left", fill="both", expand=True, pady=(10, 0))
        sys_vsb.pack(side="right", fill="y", pady=(10, 0))
        self._refresh_system()
        return view

    def _run_check(self):
        """Run project_check.py in-process and show the result in the panel."""
        self.set_status("运行一致性自检…")
        self.update_idletasks()
        try:
            sys.path.insert(0, HERE)
            import project_check as PC
            report = PC.run_all(ROOT)
        except Exception as exc:
            messagebox.showwarning("自检失败", str(exc))
            self.set_status("自检无法运行：" + str(exc))
            return
        lines = ["一致性自检 · %s" % time.strftime("%H:%M:%S"), ""]
        for item in report.get("checks", []):
            lines.append("[%s] %-22s %s" % (
                "PASS" if item["ok"] else "FAIL", item["name"], item["detail"]))
        lines.append("")
        lines.append("==== %s ====" % ("PASS" if report.get("ok") else "FAIL"))
        self.sys_text.delete("1.0", "end")
        self.sys_text.insert("end", "\n".join(lines))
        self.set_status("自检：%s" % ("全部通过" if report.get("ok") else "存在失败项"))

    def _ffmpeg_label(self):
        if not self.ffmpeg:
            return "未找到（ogg/mp3 播放与实测校验不可用）"
        name = os.path.basename(self.ffmpeg)
        folder = os.path.dirname(self.ffmpeg)
        if len(folder) > 46:
            folder = "…" + folder[-45:]
        return "%s\n                      %s" % (name, folder)

    def _refresh_system(self):
        stats = self.catalog.get("stats", {})
        try:
            import numpy  # noqa: F401  (probe only)
            numpy_v = numpy.__version__
        except Exception:
            numpy_v = "未安装"
        lib_count = sum(1 for _f in os.listdir(SOUNDS_DIR)
                        if _f.lower().endswith(AUDIO_EXT)) if os.path.isdir(SOUNDS_DIR) else 0
        specs_count = 0
        for _d, _s, files in os.walk(SPECS_DIR):
            specs_count += sum(1 for f in files if f.lower().endswith(AUDIO_EXT))
        lines = [
            "规模",
            "  MCP 工具          %d" % stats.get("mcp_tools", 0),
            "  CLI 路由          %d" % stats.get("cli_routes", 0),
            "  程序化设计        %d" % stats.get("procedural_designs", 0),
            "  回归检查          %d" % stats.get("regression_checks", 0),
            "  一致性检查        %d" % stats.get("consistency_checks", 0),
            "  库内音频          %d" % lib_count,
            "  生成产物          %d" % specs_count,
            "",
            "环境",
            "  Python            %s" % sys.version.split()[0],
            "  tkinter           %s" % tk.TkVersion,
            "  numpy             %s" % numpy_v,
            "  ffmpeg            %s" % (self._ffmpeg_label()),
            "",
            "自检",
            "  python scripts/project_check.py --no-copy",
            "  python scripts/smoke_test.py",
            "",
            "广告位（references/ads.json）",
            "  banner            %s" % ("LIVE" if self.ads.banner_cfg.get("enabled") else "OFF"),
            "  pre-roll          %s" % ("LIVE" if self.ads.preroll_cfg.get("enabled") else "OFF"),
            "  interstitial      %s" % ("LIVE" if (self.ads.config.get("interstitial") or {}).get("enabled") else "OFF"),
            "",
            "Agent 打开方式",
            "  MCP   open_console  {tab, select}",
            "  CLI   python scripts/sfx.py launch_ui --tab specs",
        ]
        self.sys_text.delete("1.0", "end")
        self.sys_text.insert("end", "\n".join(lines))
        self.set_status("系统信息已更新")

    # -- agent bridge -------------------------------------------------------
    def apply_request(self, req):
        """Apply {tab, select} sent by launch_ui (or --tab/--select)."""
        if not req:
            return
        tab = (req.get("tab") or "").strip().lower() or None
        if tab == "__quit__":
            self._on_close()
            return
        target = (req.get("select") or "").strip() or None
        if not tab and target:
            tab = self._infer_tab(target)
        if tab in self.views:
            self.show_tab(tab)
        if target:
            self.after(60, lambda: self._apply_selection(tab or self._active_tab,
                                                         target))
        elif tab:
            self.set_status("%s · 已就绪" % TAB_LABELS.get(tab, tab))

    def _infer_tab(self, target):
        low = target.lower()
        if low.startswith("specs_output") or os.path.abspath(target).lower().startswith(
                os.path.abspath(SPECS_DIR).lower()):
            return "specs"
        if any(low.endswith(ext) for ext in AUDIO_EXT):
            return "specs" if "specs" in low else "library"
        return "library"

    def _apply_selection(self, tab, target):
        if tab == "specs":
            self._select_spec(target)
        elif tab == "library":
            self._select_library(target)

    def _select_spec(self, target):
        path = target if os.path.isabs(target) else os.path.join(ROOT, target)
        try:
            rel = os.path.relpath(path, SPECS_DIR).replace("\\", "/")
        except ValueError:
            return
        iid = rel
        if iid not in self.spec_paths:
            base = os.path.basename(path)
            iid = next((k for k in self.spec_paths
                        if os.path.basename(k) == base), "")
            if not iid:
                self.set_status("未找到产物：" + target)
                return
        parent = os.path.dirname(iid)
        while parent:
            if self.spec_tree.exists(parent):
                self.spec_tree.item(parent, open=True)
            parent = os.path.dirname(parent)
        self.spec_tree.selection_set(iid)
        self.spec_tree.see(iid)
        self._on_spec()

    def _select_library(self, target):
        low = target.lower()
        hit = next((i for i, r in enumerate(self.lib_rows)
                    if r["id"].lower() == low), None)
        if hit is None:
            hit = next((i for i, r in enumerate(self.lib_rows)
                        if low in r["id"].lower()), None)
        if hit is None:
            self.set_status("未找到音效：" + target)
            return
        if hit not in self._lib_visible:
            self.lib_search.set("")
            self._filter_library()
        iid = str(hit)
        if self.lib_tree.exists(iid):
            self.lib_tree.selection_set(iid)
            self.lib_tree.see(iid)
            self._on_library()

    # -- IPC with launch_ui -------------------------------------------------
    def _read_cmd_seq(self):
        data = load_json(CMD_PATH, {})
        return int(data.get("seq", 0) or 0)

    def _poll_cmd(self):
        try:
            if os.path.isfile(CMD_PATH):
                req = load_json(CMD_PATH, {})
                seq = int(req.get("seq", 0) or 0)
                if seq > self._cmd_seq:
                    self._cmd_seq = seq
                    self.deiconify()
                    self.lift()
                    self.focus_force()
                    self.apply_request(req)
        except Exception:
            pass
        self.after(700, self._poll_cmd)

    def _write_state(self):
        save_json(STATE_PATH, {"pid": os.getpid(), "started": time.time(),
                               "root": ROOT})
        self._state_written = True

    def _on_close(self):
        try:
            state = load_json(STATE_PATH, {})
            if state.get("pid") == os.getpid():
                os.remove(STATE_PATH)
        except Exception:
            pass
        self.destroy()

    # -- misc ---------------------------------------------------------------
    def refresh(self):
        self.catalog = load_json(CATALOG_PATH, self.catalog)
        self.ffmpeg = find_ffmpeg()
        self._load_library_rows()
        self._load_specs()
        self._refresh_system()
        self.set_status("已刷新")

    def mainloop(self, n=0):
        self._write_state()
        return super().mainloop(n)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sound Effect Resolver desktop console")
    ap.add_argument("--tab", choices=list(TABS), help="initial view")
    ap.add_argument("--select", help="sound id or audio file to preselect")
    a = ap.parse_args(argv)
    app = App(tab=a.tab, select=a.select)
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
