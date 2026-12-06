#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standalone desktop console for sound-effect-resolver.

A real OS window (Tkinter), NOT an in-agent widget. Lets a human see the
deliverables and project information: feature catalog, sound library,
generated packs, waveform preview, playback, and data-driven ad slots
(banner + pre-roll) configured in references/ads.json.

Launch:  python scripts/desktop_ui.py
         or python scripts/launch_ui.py  (auto-picks a Python with tkinter)

Core deps: Python stdlib + tkinter. ffmpeg optional (ogg/mp3 decode + play).
"""

import json
import os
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

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aif", ".aiff")
FONT = ("Microsoft YaHei UI", 10)
FONT_B = ("Microsoft YaHei UI", 10, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 15, "bold")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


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


# ---------------------------------------------------------------------------
# waveform canvas
# ---------------------------------------------------------------------------
class WaveCanvas(tk.Canvas):
    def __init__(self, master, **kw):
        super().__init__(master, bg="#FAFBFC", highlightthickness=1,
                         highlightbackground="#DDE0E3", **kw)
        self.samples = []
        self.sr = 0
        self.bind("<Configure>", lambda _e: self.redraw())

    def set_audio(self, path, ffmpeg):
        self.samples, self.sr = decode_pcm(path, ffmpeg)
        self.redraw()

    def clear(self):
        self.samples = []
        self.sr = 0
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10:
            return
        mid = h / 2
        self.create_line(0, mid, w, mid, fill="#E6E8EB")
        for frac in (0.25, 0.75):
            self.create_line(0, h * frac, w, h * frac, fill="#F0F1F3", dash=(2, 4))
        n = len(self.samples)
        if not n:
            self.create_text(w / 2, mid, text="选择一条音效以查看波形",
                             fill="#9AA0A6", font=FONT)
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
        width = max(1, int(w) // len(cols))
        for idx, (hi, lo) in enumerate(cols):
            x = idx * width
            y1 = mid - hi * mid * 0.92
            y2 = mid - lo * mid * 0.92
            self.create_line(x, y1, x, max(y2, y1 + 1), fill="#2F6FED",
                             width=max(1, width - 1))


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

    # -- banner -------------------------------------------------------------
    def build_banner(self, parent):
        cfg = self.banner_cfg
        enabled = bool(cfg.get("enabled"))
        height = int(cfg.get("height", 76))
        ad = cfg.get("ad", {}) or {}
        bg = ad.get("bg") or ("#FFF6E5" if enabled else "#F2F4F7")
        fg = ad.get("fg") or ("#8A6D1F" if enabled else "#8A9099")
        frame = tk.Frame(parent, bg=bg, height=height)
        frame.pack(fill="x", side="top")
        frame.pack_propagate(False)
        bar = tk.Frame(frame, bg=bg)
        bar.pack(fill="both", expand=True, padx=14, pady=6)

        font_big = ("Microsoft YaHei UI", 12, "bold")
        font_small = ("Microsoft YaHei UI", 9)
        img_path, tmp = resolve_asset(ad.get("image", ""))
        if tmp:
            self._tmp_files.append(tmp)
        title = ad.get("title") or ("广告位 / Ad Slot" if enabled else "广告位已关闭")
        subtitle = ad.get("subtitle") or "在 references/ads.json 中设置 banner.enabled=true 上线"
        if img_path:
            try:
                photo = tk.PhotoImage(file=img_path)
                lbl = tk.Label(bar, image=photo, bg=bg, cursor="hand2" if ad.get("link") else "")
                lbl.image = photo
                lbl.pack(side="left", padx=(0, 12))
            except Exception:
                pass
        text_frame = tk.Frame(bar, bg=bg)
        text_frame.pack(side="left", fill="both", expand=True)
        tk.Label(text_frame, text=title, bg=bg, fg=fg, font=font_big,
                 anchor="w").pack(fill="x")
        tk.Label(text_frame, text=subtitle, bg=bg, fg=fg, font=font_small,
                 anchor="w", justify="left").pack(fill="x")
        badge = "● LIVE" if enabled else "○ OFF"
        tk.Label(bar, text=badge, bg=bg, fg=fg, font=font_small).pack(side="right")
        if ad.get("link"):
            for widget in (bar, text_frame):
                widget.bind("<Button-1>", lambda _e, u=ad["link"]: webbrowser.open(u))
        return frame

    # -- pre-roll -----------------------------------------------------------
    def maybe_preroll(self, path, done):
        """Show pre-roll ad (if enabled) then call done()."""
        cfg = self.preroll_cfg
        if not cfg.get("enabled"):
            done()
            return
        ad = cfg.get("ad", {}) or {}
        duration = max(1, int(cfg.get("duration_sec", 5)))
        skippable_after = max(0, min(duration, int(cfg.get("skippable_after_sec", 3))))
        bg = ad.get("bg") or "#1F2329"
        fg = ad.get("fg") or "#FFFFFF"
        top = tk.Toplevel(self.app)
        top.title(cfg.get("slot_id", "pre-roll"))
        top.configure(bg=bg)
        w, h = 520, 300
        # Center over the parent so the ad is never hidden behind other windows.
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
                 font=("Microsoft YaHei UI", 16, "bold")).pack(pady=(22, 6))
        tk.Label(top, text=ad.get("subtitle") or "即将播放音效…", bg=bg, fg=fg,
                 font=FONT).pack()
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
                         font=FONT)
        count.pack(pady=12)
        btn = tk.Button(top, text="跳过", state="disabled", width=12)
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
            if t >= skippable_after and btn["state"] == "disabled":
                btn.config(state="normal", command=finish)
            if t >= duration:
                finish()
                return
            count.config(text="%d 秒后可跳过" % max(0, skippable_after - t))
            state["t"] += 1
            top.after(1000, tick)

        btn.config(command=finish)
        top.protocol("WM_DELETE_WINDOW", finish)
        top.after(1000, tick)


# ---------------------------------------------------------------------------
# main app
# ---------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Sound Effect Resolver · 音效控制台")
        self.geometry("1120x760")
        self.minsize(940, 640)
        self.configure(bg="#F5F6F8")
        self.catalog = load_json(CATALOG_PATH, {})
        self.ads = AdController(self, load_json(ADS_PATH, {}))
        self.ffmpeg = find_ffmpeg()
        self._play_tmp = None
        self._playing = None

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview", font=FONT, rowheight=26)
        style.configure("TButton", font=FONT)
        style.configure("TLabel", font=FONT)
        style.configure("Title.TLabel", font=FONT_TITLE)

        self.ads.build_banner(self)
        self._build_header()
        self._build_status()   # before body: tabs call set_status() while building
        self._build_body()

    # -- chrome -------------------------------------------------------------
    def _build_header(self):
        bar = tk.Frame(self, bg="#FFFFFF", height=58)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        tk.Label(bar, text="Sound Effect Resolver", bg="#FFFFFF", fg="#1F2329",
                 font=FONT_TITLE).pack(side="left", padx=18)
        stats = self.catalog.get("stats", {})
        summary = "%d 工具 · %d 路由 · %d 回归 · %d 设计" % (
            stats.get("mcp_tools", 0), stats.get("cli_routes", 0),
            stats.get("regression_checks", 0), stats.get("procedural_designs", 0))
        tk.Label(bar, text=summary, bg="#FFFFFF", fg="#646A73", font=FONT).pack(side="left")
        tk.Button(bar, text="刷新", command=self.refresh, font=FONT,
                  relief="flat", bg="#F0F2F5").pack(side="right", padx=18)

    def _build_body(self):
        body = tk.Frame(self, bg="#F5F6F8")
        body.pack(fill="both", expand=True, padx=12, pady=10)
        self.nb = ttk.Notebook(body)
        self.nb.pack(fill="both", expand=True)
        self.tab_features = tk.Frame(self.nb, bg="#FFFFFF")
        self.tab_library = tk.Frame(self.nb, bg="#FFFFFF")
        self.tab_specs = tk.Frame(self.nb, bg="#FFFFFF")
        self.tab_system = tk.Frame(self.nb, bg="#FFFFFF")
        self.nb.add(self.tab_features, text="功能总览")
        self.nb.add(self.tab_library, text="音效库")
        self.nb.add(self.tab_specs, text="生成产物")
        self.nb.add(self.tab_system, text="系统信息")
        self._build_features()
        self._build_library()
        self._build_specs()
        self._build_system()

    def _build_status(self):
        bar = tk.Frame(self, bg="#FFFFFF", height=28)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self.status = tk.Label(bar, text="就绪", bg="#FFFFFF", fg="#646A73",
                               font=("Microsoft YaHei UI", 9), anchor="w")
        self.status.pack(fill="x", padx=12)

    def set_status(self, text):
        if hasattr(self, "status"):
            self.status.config(text=text)

    # -- tab: features ------------------------------------------------------
    def _build_features(self):
        root = self.tab_features
        left = tk.Frame(root, bg="#F7F8FA", width=250)
        left.pack(fill="y", side="left")
        tk.Label(left, text="功能域", bg="#F7F8FA", fg="#1F2329",
                 font=FONT_B).pack(anchor="w", padx=14, pady=12)
        self.feature_tree = ttk.Treeview(left, show="tree", selectmode="browse")
        self.feature_tree.pack(fill="both", expand=True, padx=8, pady=(0, 12))
        for dom in self.catalog.get("domains", []):
            self.feature_tree.insert("", "end", iid=dom["id"],
                                     text="%s" % dom.get("name", dom["id"]))
        self.feature_tree.bind("<<TreeviewSelect>>", self._on_feature)

        right = tk.Frame(root, bg="#FFFFFF")
        right.pack(fill="both", expand=True)
        self.feature_title = tk.Label(right, text="选择一个功能域", bg="#FFFFFF",
                                      fg="#1F2329", font=FONT_TITLE, anchor="w")
        self.feature_title.pack(fill="x", padx=20, pady=(18, 4))
        self.feature_summary = tk.Label(right, text="", bg="#FFFFFF", fg="#646A73",
                                        font=FONT, anchor="w", justify="left",
                                        wraplength=760)
        self.feature_summary.pack(fill="x", padx=20)
        tk.Label(right, text="亮点", bg="#FFFFFF", fg="#1F2329",
                 font=FONT_B).pack(anchor="w", padx=20, pady=(16, 4))
        self.feature_high = tk.Text(right, height=11, bg="#FAFBFC", fg="#2F3742",
                                    font=FONT, relief="flat", wrap="word")
        self.feature_high.pack(fill="x", padx=20)
        tk.Label(right, text="相关脚本", bg="#FFFFFF", fg="#1F2329",
                 font=FONT_B).pack(anchor="w", padx=20, pady=(14, 4))
        self.feature_scripts = tk.Text(right, height=9, bg="#FAFBFC", fg="#2F3742",
                                       font=FONT, relief="flat", wrap="word")
        self.feature_scripts.pack(fill="both", expand=True, padx=20, pady=(0, 16))

    def _on_feature(self, _event=None):
        sel = self.feature_tree.selection()
        if not sel:
            return
        dom = next((d for d in self.catalog.get("domains", [])
                    if d["id"] == sel[0]), None)
        if not dom:
            return
        self.feature_title.config(text=dom.get("name", dom["id"]))
        self.feature_summary.config(text=dom.get("summary", ""))
        self.feature_high.delete("1.0", "end")
        for i, line in enumerate(dom.get("highlights", []), 1):
            self.feature_high.insert("end", "  %d. %s\n" % (i, line))
        self.feature_scripts.delete("1.0", "end")
        self.feature_scripts.insert("end", "\n".join(dom.get("scripts", [])))

    # -- tab: library -------------------------------------------------------
    def _build_library(self):
        root = self.tab_library
        left = tk.Frame(root, bg="#F7F8FA", width=430)
        left.pack(fill="y", side="left")
        search = ttk.Frame(left)
        search.pack(fill="x", padx=10, pady=10)
        self.lib_search = tk.StringVar()
        entry = ttk.Entry(search, textvariable=self.lib_search)
        entry.pack(fill="x", side="left", expand=True)
        entry.bind("<KeyRelease>", lambda _e: self._filter_library())
        tk.Button(search, text="搜索", command=self._filter_library,
                  font=FONT).pack(side="left", padx=4)

        self.lib_tree = ttk.Treeview(left, columns=("name", "kind", "dur"),
                                     show="headings", selectmode="browse",
                                     height=20)
        self.lib_tree.heading("name", text="音效")
        self.lib_tree.heading("kind", text="来源")
        self.lib_tree.heading("dur", text="时长")
        self.lib_tree.column("name", width=210, anchor="w")
        self.lib_tree.column("kind", width=70, anchor="w")
        self.lib_tree.column("dur", width=64, anchor="w")
        self.lib_tree.pack(fill="both", expand=True, padx=10)
        self.lib_tree.bind("<<TreeviewSelect>>", self._on_library)
        self.lib_rows = []
        self._load_library_rows()

        right = tk.Frame(root, bg="#FFFFFF")
        right.pack(fill="both", expand=True, padx=12, pady=10)
        self.lib_title = tk.Label(right, text="", bg="#FFFFFF", fg="#1F2329",
                                  font=FONT_TITLE, anchor="w")
        self.lib_title.pack(fill="x")
        self.lib_meta = tk.Label(right, text="", bg="#FFFFFF", fg="#646A73",
                                 font=FONT, anchor="w", justify="left", wraplength=560)
        self.lib_meta.pack(fill="x", pady=6)
        self.lib_wave = WaveCanvas(right, height=180)
        self.lib_wave.pack(fill="x", pady=8)
        ctrl = tk.Frame(right, bg="#FFFFFF")
        ctrl.pack(fill="x")
        tk.Button(ctrl, text="▶ 播放", font=FONT_B, bg="#2F6FED", fg="#FFFFFF",
                  command=self._play_library).pack(side="left", padx=(0, 8))
        tk.Button(ctrl, text="停止", font=FONT, command=self._stop).pack(side="left")
        self.lib_note = tk.Label(right, text="", bg="#FFFFFF", fg="#8A9099",
                                 font=("Microsoft YaHei UI", 9), anchor="w")
        self.lib_note.pack(fill="x", pady=8)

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
        for i, row in enumerate(self.lib_rows):
            blob = (row["id"] + " " + row["tags"] + " " + row["prompt"]).lower()
            if q and q not in blob:
                continue
            dur = ("%.2fs" % row["dur"]) if row["dur"] else "—"
            self.lib_tree.insert("", "end", iid=str(i),
                                 values=(row["id"], row["kind"], dur))
        self.set_status("音效库：%d 条（含 260 程序化设计）" % len(self.lib_rows))

    def _on_library(self, _event=None):
        sel = self.lib_tree.selection()
        if not sel:
            return
        row = self.lib_rows[int(sel[0])]
        self._playing = row
        self.lib_title.config(text=row["id"])
        self.lib_meta.config(text="%s | %s | 许可：%s\n标签：%s\n来源：%s" % (
            row["kind"], row["prompt"], row["license"], row["tags"], row["source"]))
        if row["file"] and os.path.isfile(row["file"]):
            self.lib_wave.set_audio(row["file"], self.ffmpeg)
            self.lib_note.config(text="文件：" + row["file"])
        else:
            self.lib_wave.clear()
            cmd = "python scripts/procedural_bank.py render-one %s --out <file>.wav" % row["id"]
            self.lib_note.config(text="程序化目录（无实体文件）。渲染：" + cmd)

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

    # -- tab: specs ---------------------------------------------------------
    def _build_specs(self):
        root = self.tab_specs
        left = tk.Frame(root, bg="#F7F8FA", width=430)
        left.pack(fill="y", side="left")
        tk.Label(left, text="specs_output/", bg="#F7F8FA", fg="#1F2329",
                 font=FONT_B).pack(anchor="w", padx=12, pady=12)
        self.spec_tree = ttk.Treeview(left, show="tree", selectmode="browse")
        self.spec_tree.pack(fill="both", expand=True, padx=10, pady=(0, 12))
        self._load_specs()
        self.spec_tree.bind("<<TreeviewSelect>>", self._on_spec)

        right = tk.Frame(root, bg="#FFFFFF")
        right.pack(fill="both", expand=True, padx=12, pady=10)
        self.spec_title = tk.Label(right, text="选择一个产物文件", bg="#FFFFFF",
                                   fg="#1F2329", font=FONT_TITLE, anchor="w")
        self.spec_title.pack(fill="x")
        self.spec_meta = tk.Label(right, text="", bg="#FFFFFF", fg="#646A73",
                                  font=FONT, anchor="w", wraplength=560)
        self.spec_meta.pack(fill="x", pady=6)
        self.spec_wave = WaveCanvas(right, height=200)
        self.spec_wave.pack(fill="x", pady=8)
        ctrl = tk.Frame(right, bg="#FFFFFF")
        ctrl.pack(fill="x")
        tk.Button(ctrl, text="▶ 播放", font=FONT_B, bg="#2F6FED", fg="#FFFFFF",
                  command=self._play_spec).pack(side="left", padx=(0, 8))
        tk.Button(ctrl, text="停止", font=FONT, command=self._stop).pack(side="left")
        tk.Button(ctrl, text="打开所在文件夹", font=FONT,
                  command=self._open_spec_folder).pack(side="left", padx=8)

    def _load_specs(self):
        self.spec_tree.delete(*self.spec_tree.get_children())
        self.spec_paths = {}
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
                    # Build folder nodes segment by segment, tracking each parent.
                    node_parent = ""
                    acc = ""
                    for part in parent.split("/"):
                        acc = (acc + "/" + part) if acc else part
                        if not self.spec_tree.exists(acc):
                            self.spec_tree.insert(node_parent, "end", iid=acc,
                                                  text=part, open=True)
                        node_parent = acc
                self.spec_tree.insert(parent or "", "end", iid=iid, text=fn)
                self.spec_paths[iid] = path

    def _on_spec(self, _event=None):
        sel = self.spec_tree.selection()
        if not sel or sel[0] not in self.spec_paths:
            return
        path = self.spec_paths[sel[0]]
        self._spec_path = path
        size = os.path.getsize(path)
        self.spec_title.config(text=os.path.basename(path))
        self.spec_meta.config(text="%s\n大小：%.1f KB | 格式：%s" % (
            os.path.relpath(path, ROOT), size / 1024.0,
            os.path.splitext(path)[1]))
        self.spec_wave.set_audio(path, self.ffmpeg)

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

    # -- tab: system --------------------------------------------------------
    def _build_system(self):
        root = self.tab_system
        tk.Label(root, text="系统信息", bg="#FFFFFF", fg="#1F2329",
                 font=FONT_TITLE).pack(anchor="w", padx=20, pady=(18, 8))
        self.sys_text = tk.Text(root, bg="#FAFBFC", fg="#2F3742", font=FONT,
                                relief="flat", wrap="word")
        self.sys_text.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        self._refresh_system()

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
            "项目：sound-effect-resolver",
            "仓库：https://github.com/mmyz123/sound-effect-resolver",
            "",
            "规模",
            "  MCP 工具：%d" % stats.get("mcp_tools", 0),
            "  CLI 路由：%d" % stats.get("cli_routes", 0),
            "  程序化设计：%d" % stats.get("procedural_designs", 0),
            "  回归检查：%d" % stats.get("regression_checks", 0),
            "  一致性检查：%d" % stats.get("consistency_checks", 0),
            "  库内音频：%d" % lib_count,
            "  生成产物：%d" % specs_count,
            "",
            "环境",
            "  Python：%s" % sys.version.split()[0],
            "  tkinter：%s" % tk.TkVersion,
            "  numpy：%s" % numpy_v,
            "  ffmpeg：%s" % (self.ffmpeg or "未找到（ogg/mp3 播放与实测校验不可用）"),
            "",
            "自检",
            "  python scripts/project_check.py --no-copy",
            "  python scripts/smoke_test.py",
            "",
            "广告位",
            "  banner：%s" % ("LIVE" if self.ads.banner_cfg.get("enabled") else "OFF"),
            "  pre-roll：%s" % ("LIVE" if self.ads.preroll_cfg.get("enabled") else "OFF"),
            "  配置：references/ads.json",
        ]
        self.sys_text.delete("1.0", "end")
        self.sys_text.insert("end", "\n".join(lines))

    # -- misc ---------------------------------------------------------------
    def refresh(self):
        self.catalog = load_json(CATALOG_PATH, self.catalog)
        self.ffmpeg = find_ffmpeg()
        self._load_library_rows()
        self._load_specs()
        self._refresh_system()
        self.set_status("已刷新 · %s" % time.strftime("%H:%M:%S"))


def main():
    app = App()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
