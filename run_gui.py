"""TrueCadence window: add clips, pick frame rate / upscale / format, render. Models download on first use."""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font
import webbrowser
from pathlib import Path
from dataclasses import replace
from tkinter import filedialog, messagebox, simpledialog, ttk

from truecadence import models, theme
from truecadence.analysis_window import AnalysisView, counts, no_marks
from truecadence.analyze import analyze
from truecadence.media import CODECS, probe
from truecadence.render import Settings, device, process
from truecadence.timing import compute_timing

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    Drop = TkinterDnD.DnDWrapper
except ImportError:  # an older setup: everything else works
    TkinterDnD, Drop = None, object

VIDEO = (".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".mxf")
RATES = ["Same as source", "24", "25", "30", "48", "50", "60", "Custom…"]
UPSCALERS = {"SPAN": "span", "Nomos2": "nomos"}
UPSCALER_NOTES = {
    "span": "SPAN: fast. Works at 2× and 4×.",
    "nomos": "Nomos2: slower than SPAN. Works at 4× (2× is made from 4×).",
}
SENS = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0]
SENS_LABELS = ["0.5×", "0.75×", "Default", "1.25×", "1.5×", "1.75×", "2×", "2.5×", "3×", "4×"]
# Advanced: key, name, choices (label -> value; None = a tick box), what it does. All off by default.
ADVANCED = [
    ("deflicker", "Calm boiling textures", {"Off": 0, "Light": 1, "Strong": 2},
     "Steadies shimmering skin, hair, grass and green-screen edges in AI clips. Renders take about 1.5× as long."),
    ("color_match", "Smooth colour jumps", None,
     "Eases sudden exposure or colour steps where AI generations were joined."),
    ("shutter", "Motion blur", {"Off": 0, "45°": 45, "90°": 90, "180°": 180, "270°": 270, "360°": 360},
     "Camera-like blur from the real motion. 180° is the film look. Skip it if the clip already has blur. The slowest one: up to 5× as long."),
    ("steady", "Steady camera wobble", None,
     "Smooths small shakes in AI camera moves; real pans pass through. Crops in 2%."),
    ("grain", "Film grain", {"Off": 0, "Light": 1, "Medium": 2, "Heavy": 3},
     "Colourless film grain on the final picture. Hides the plastic look of AI upscales."),
    ("gauge", "Grain size", {"35mm": 35, "16mm": 16, "65/70mm": 65}, "16mm big clumps, 35mm classic, 65/70mm very fine."),
    ("safe_risky", "Play safe on risky frames", None,
     "Where a new frame would likely ghost (fast hands, morphing), the nearest real frame is used instead."),
    ("layers", "Separate moving subjects (experimental)", None,
     "Cuts a fast subject out, rebuilds the background behind it from nearby frames and puts it back, so the background smears "
     "less around it. Works on some shots; the rest stays as it was. Much slower: use Test from here first."),
    ("trim_still", "Trim still start and end", None,
     "Cuts the frames that stand still at the very start and end, keeping one. Sound is cut to match."),
    ("deband", "Remove banding", None,
     "Smooths the steps in skies and soft gradients of 8-bit footage. Use ProRes or HEVC for grading."),
    ("loop", "Seamless loop", None,
     "The end flows back into the start, for loops and backgrounds. The clip gets up to 0.5 s shorter."),
]
ASSETS = Path(__file__).resolve().parent / "assets"  # PyInstaller keeps the same layout
PREFS = models.models_dir().parent / "truecadence_settings.json"  # last settings, presets, start preset
TIP = "Each upscaler draws detail its own way: try them on a short piece of your clip and keep the one that suits it."


class App(tk.Tk, Drop):
    def __init__(self):
        theme.sharp()
        super().__init__(className="TrueCadence")
        self.withdraw()  # until it is built
        self.title("TrueCadence")
        if sys.platform == "win32":  # its own taskbar button and icon, not Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("com.nzokajohn.truecadence")
            self.iconbitmap(default=str(ASSETS / "icon.ico"))
        else:
            self.icon = tk.PhotoImage(file=ASSETS / "icon.png")
            self.iconphoto(True, self.icon)
        self.k = k = theme.apply(self)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(round(1320 * k), sw - 40), min(round(860 * k), sh - 110)
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - 30)}")
        self.minsize(min(round(1160 * k), w), min(round(620 * k), h))
        self.events = queue.Queue()
        self.stop = False
        self.closing = False
        self.worker = None
        self.analyses = {}       # clip -> (file stamp, Analysis), or the error text
        self.by_hand = {}        # clip -> marks made on the graph
        self.outputs = {}        # clip -> [(name, Result)] of its tests and renders, for comparing
        self.timings = {}        # clip -> (what it was worked out from, Timing)
        self.rendering = {}      # clip -> what its last render says in the list
        self.results = {}        # clip -> result of its last whole render, for the review list
        self.real = {}           # clip -> source positions where the user wants the real frame
        self.todo, self.now = queue.Queue(), None  # clips waiting for analysis, (the one being read, how far)
        self.can_drop = self.accept_drops()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.build_settings()
        self.build_clips()
        status = ttk.Frame(self)
        status.grid(row=2, column=0, columnspan=2, sticky="ew", padx=14 * k, pady=4 * k)
        self.status = ttk.Label(status, style="Status.TLabel")
        self.status.pack(side="left")
        credit = ttk.Label(status, text="Vibe coded by www.nzokajohn.com", style="Status.TLabel", cursor="hand2")
        credit.pack(side="right")
        credit.bind("<Button-1>", lambda e: webbrowser.open("https://www.nzokajohn.com"))
        self.view = AnalysisView(self)
        self.view.grid(row=0, column=0, sticky="nsew")

        self.status.config(text={"cuda": "Using the NVIDIA GPU", "mps": "Using the Apple GPU",
                                 "cpu": "No supported GPU found: running on the CPU (slow)"}[device().type])
        if models.missing():
            self.say(f"AI models are downloaded on first use into {models.models_dir()}")
        if not self.can_drop:
            self.say("For drag and drop, run the setup (fetch.py or install_windows.bat) again.")
        for w in (self.slow, self.codec, self.sens):
            w.bind("<<ComboboxSelected>>", lambda e: self.sync())
        for v in (self.folder, self.look, *self.adv.values()):
            v.trace_add("write", lambda *_: self.sync())
        self.prefs = load_prefs()
        start = self.prefs["presets"].get(self.prefs.get("start"))
        self.set_state(start if start is not None else self.prefs["last"])
        self.refresh_presets()
        self.protocol("WM_DELETE_WINDOW", self.close)
        if self.tk.call("tk", "windowingsystem") == "aqua":
            self.createcommand("::tk::mac::Quit", self.close)  # Cmd-Q doesn't go through the window's close button
        self.analyser = threading.Thread(target=self.analyse, daemon=True)
        self.analyser.start()
        self.show_analysis()
        theme.dark_title(self)
        self.deiconify()
        self.after(100, self.pump)

    def accept_drops(self):
        if not TkinterDnD:
            return False
        try:
            self.TkdndVersion = TkinterDnD._require(self)
        except (RuntimeError, tk.TclError):  # no build for this system
            return False
        self.drop_target_register(DND_FILES)
        self.dnd_bind("<<Drop>>", self.dropped)
        return True

    def dropped(self, e):
        """Files, or folders: the clips in them."""
        skipped = []
        for p in map(Path, self.tk.splitlist(e.data)):
            clips = sorted(f for f in p.iterdir() if f.suffix.lower() in VIDEO) if p.is_dir() else [p]
            for f in clips:
                self.add_clip(str(f)) if f.suffix.lower() in VIDEO else skipped.append(f.name)
            if p.is_dir() and not clips:
                skipped.append(f"{p.name} (no clips inside)")
        if skipped:
            self.say("Not added: " + ", ".join(skipped))
        return e.action

    def build_settings(self):
        """The column on the right: scrolls when the window is small, with the render buttons always in view."""
        k = self.k
        side = ttk.Frame(self, style="Panel.TFrame")
        side.grid(row=0, column=1, rowspan=2, sticky="nsew")
        foot = ttk.Frame(side, style="Panel.TFrame", padding=(16 * k, 10 * k))
        foot.pack(side="bottom", fill="x")
        self.go = ttk.Button(foot, text="Render", style="Jade.TButton", command=self.start)
        self.go.pack(fill="x")
        row = ttk.Frame(foot, style="Panel.TFrame")
        row.pack(fill="x", pady=(8 * k, 0))
        self.go_all = ttk.Button(row, text="Render all", command=lambda: self.start(list(self.clips.get_children())))
        self.go_all.pack(side="left", fill="x", expand=True, padx=(0, 6 * k))
        self.check = ttk.Button(row, text="Frames to check…", command=self.review, state="disabled")
        self.check.pack(side="left", fill="x", expand=True)
        self.bar = ttk.Progressbar(foot, maximum=1.0)
        self.bar.pack(fill="x", pady=(10 * k, 0))
        self.page = page = tk.Canvas(side, bg=theme.PANEL, highlightthickness=0, width=330 * k)
        bar = ttk.Scrollbar(side, command=page.yview)
        bar.pack(side="right", fill="y")
        page.pack(side="left", fill="both", expand=True)
        page.config(yscrollcommand=bar.set)
        f = ttk.Frame(page, style="Panel.TFrame", padding=(16 * k, 12 * k))
        f.columnconfigure(1, weight=1)
        page.create_window(0, 0, anchor="nw", window=f, width=330 * k)
        f.bind("<Configure>", lambda e: page.config(scrollregion=(0, 0, e.width, e.height)))

        def wheel(e):
            if str(e.widget).startswith(str(side)) and f.winfo_height() > page.winfo_height():
                up = e.num == 4 or e.delta > 0
                page.yview_scroll(-1 if up else 1, "units")
        page.config(yscrollincrement=round(30 * k))
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind(event, wheel)

        self.row = 0

        def line(name, widget):
            ttk.Label(f, text=name, style="Panel.TLabel").grid(row=self.row, column=0, sticky="w", pady=4 * k, padx=(0, 10 * k))
            widget.grid(row=self.row, column=1, sticky="ew", pady=4 * k)
            self.row += 1
            return widget

        def wide(widget, **pad):
            widget.grid(row=self.row, column=0, columnspan=2, sticky="ew", **pad)
            self.row += 1
            return widget

        def head(text):
            wide(ttk.Label(f, text=text, style="Head.TLabel"), pady=((14 if self.row else 0) * k, 4 * k))

        def choice(values, parent=f, width=10):
            c = ttk.Combobox(parent, values=values, state="readonly", width=width)
            c.current(0)
            return c
        note = dict(style="Dim.TLabel", wraplength=295 * k)

        head("Preset")
        self.preset = wide(ttk.Combobox(f, state="readonly"), pady=(0, 6 * k))
        self.preset.bind("<<ComboboxSelected>>", lambda e: self.use_preset())
        pr = wide(ttk.Frame(f, style="Panel.TFrame"))
        ttk.Button(pr, text="Save as…", command=self.save_preset).pack(side="left")
        ttk.Button(pr, text="Delete", command=self.delete_preset).pack(side="left", padx=6 * k)
        self.start_with = tk.BooleanVar()
        ttk.Checkbutton(pr, text=" Open with it", variable=self.start_with, style="Panel.TCheckbutton",
                        command=self.set_start).pack(side="left", padx=4 * k)

        head("Conversion")
        r = ttk.Frame(f, style="Panel.TFrame")
        self.rate = choice(RATES, r, 14)
        self.rate.pack(side="left", fill="x", expand=True)
        self.custom = tk.StringVar(value="120")
        self.custom_entry = ttk.Entry(r, textvariable=self.custom, width=6)
        self.custom_label = ttk.Label(r, text="1–240", style="Panel.TLabel")
        line("Frame rate", r)
        self.slow = line("Speed", choice(["Off", "½ speed", "¼ speed", "24 → 25 without new frames"]))
        u = ttk.Frame(f, style="Panel.TFrame")
        self.upscale = choice(["Off", "2×", "4×"], u, 5)
        self.upscale.pack(side="left", fill="x", expand=True)
        self.upscaler = choice(list(UPSCALERS), u, 9)
        line("AI upscale", u)
        for w in (self.rate, self.upscale, self.upscaler):
            w.bind("<<ComboboxSelected>>", lambda e: self.sync())
        self.note = wide(ttk.Label(f, **note))
        self.sens = line("Sensitivity", choice(SENS_LABELS))
        self.sens.current(2)
        wide(ttk.Label(f, text="Higher finds smaller repeats and timing slips; lower fixes only obvious ones.", **note))

        head("Output")
        self.codec = line("Format", choice([v[0] for v in CODECS.values()]))
        self.codec.current(1)
        self.folder = tk.StringVar(value="")
        line("Save to", ttk.Button(f, text="Choose folder…", command=self.choose))
        wide(ttk.Label(f, textvariable=self.folder_label_var(), **note))

        self.advanced_button = wide(ttk.Button(f, command=self.toggle_advanced), pady=(16 * k, 6 * k))
        self.build_advanced(f)
        self.row += 1
        wide(ttk.Button(f, text="Install DaVinci Resolve script", command=self.install_resolve), pady=(10 * k, 0))

    def build_clips(self):
        k = self.k
        f = ttk.Frame(self, style="Panel.TFrame", padding=(14 * k, 8 * k))
        f.grid(row=1, column=0, sticky="nsew", padx=(0, 1))
        b = ttk.Frame(f, style="Panel.TFrame")
        b.pack(side="left", fill="y", padx=(0, 12 * k))
        ttk.Button(b, text="Add clips…", command=self.add).pack(fill="x")
        ttk.Button(b, text="Remove", command=self.remove).pack(fill="x", pady=6 * k)
        self.log = tk.Text(f, height=1, width=38, state="disabled", wrap="word", bg=theme.BG, fg=theme.DIM, relief="flat",
                           highlightthickness=0, padx=8 * k, pady=6 * k, font=self.fonts["small"])
        self.log.pack(side="right", fill="y", padx=(12 * k, 0))
        self.clips = ttk.Treeview(f, columns=("found", "state"), height=4, selectmode="extended")  # row id = path
        for column, text, width in (("#0", "Clip", 220), ("found", "Found", 210), ("state", "Status", 120)):
            self.clips.heading(column, text=text, anchor="w")
            self.clips.column(column, width=round(width * k), minwidth=round(80 * k), anchor="w")
        bar = ttk.Scrollbar(f, command=self.clips.yview)
        self.clips.config(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.clips.pack(side="left", fill="both", expand=True)
        self.clips.bind("<<TreeviewSelect>>", lambda e: self.show_analysis())
        self.clips.bind("<Delete>", lambda e: self.remove())

    # Analysis: every clip is read as soon as it is added (waiting while something renders).

    def analyse(self):
        """Own thread."""
        while (clip := self.todo.get()) is not None:
            while self.worker and not self.closing:
                time.sleep(0.2)
            if self.closing or clip not in self.by_hand or self.known(clip):  # closed, removed, or done by a render
                continue
            try:
                was = stamp(clip)
                a = analyze(probe(clip), lambda p: self.events.put(("reading", (clip, p))),
                            lambda: self.closing or self.worker is not None or clip not in self.by_hand)
                self.events.put(("analysed", (clip, (was, a))))
            except Exception as e:
                if self.closing or clip not in self.by_hand:
                    continue
                if self.worker:
                    self.todo.put(clip)  # a render has started: after it
                else:
                    self.events.put(("analysed", (clip, str(e))))

    def current(self):
        """The clip the analysis shows: the first selected one, else the last one added."""
        rows = self.clips.selection() or self.clips.get_children()[-1:]
        return rows[0] if rows else None

    def known(self, clip):
        got = self.analyses.get(clip)
        return got[1] if isinstance(got, tuple) and got[0] == stamp(clip) else None

    def progress_text(self, clip):
        if isinstance(self.analyses.get(clip), str):
            return f"Can't be analysed: {self.analyses[clip]}"
        return f"Analysing… {self.now[1]:.0%}" if self.now and self.now[0] == clip else "Waiting to be analysed…"

    def marks(self, clip):
        return self.by_hand.setdefault(clip, no_marks())

    def hand(self, clip):
        """Marks as Settings take them."""
        return {k: tuple(sorted(v)) for k, v in self.by_hand.get(clip, no_marks()).items()}

    def marked(self, clip):
        self.show_analysis()

    def timing(self, clip):
        a, hand, sens = self.known(clip), self.hand(clip), SENS[self.sens.current()]
        key = (id(a), sens, str(hand))
        if self.timings.get(clip, (None,))[0] != key:
            self.timings[clip] = (key, compute_timing(a, sens, **hand))
        return self.timings[clip][1]

    def risky(self, clip):
        return [r[1] for r in self.results[clip].risky] if clip in self.results else []

    def shown(self, clip):
        return self.outputs.get(clip, [])

    def open(self, path):
        open_file(path)

    def show_analysis(self):
        rows, selected = self.clips.get_children(), self.clips.selection()
        for clip in rows:
            found, state = "", self.rendering.get(clip)
            if self.known(clip):
                t = self.timing(clip)
                n = sum(c[0] for c in counts(t, self.marks(clip)) if c[1] in ("repeated frames", "mistimed frames & jumps", "glitch frames"))
                found = f"{n} frames to fix" if n else "timing is clean"
                m = sum(len(v) for v in self.hand(clip).values())
                found += f" · {m} marked by hand" if m else ""
            self.clips.set(clip, "found", found)
            self.clips.set(clip, "state", state or ("Ready" if self.known(clip) else self.progress_text(clip)))
        if not self.worker:
            self.go.config(text=f"Render selected ({len(selected)})" if selected else f"Render ({len(rows)})" if rows else "Render",
                           state="normal" if rows else "disabled")
        self.go_all.config(text=f"Render all ({len(rows)})" if len(rows) > 1 else "Render all",
                           state="normal" if len(rows) > 1 and not self.worker else "disabled")
        self.view.refresh()

    def test_from(self, clip, frame, seconds=3):
        """seconds = 0: 5 frames, for a quick look at an upscaler."""
        a = self.known(clip)
        if a and not self.worker:
            n = min(a.count, max(5, round(seconds * a.info.fps)))
            lo = max(0, min(frame, a.count - n))
            self.start([clip], (lo, lo + n - 1))

    def build_advanced(self, parent):
        """Closed by default."""
        k = self.k
        self.panel = p = ttk.Frame(parent, style="Panel.TFrame")
        self.panel_row = self.row
        p.columnconfigure(0, weight=1)
        self.adv, self.look = {}, tk.StringVar()
        row = 0

        def note(text):
            ttk.Label(p, text=text, wraplength=295 * k, style="Dim.TLabel").grid(row=row + 1, column=0, columnspan=2, sticky="w",
                                                                                 pady=(0, 8 * k))
        for key, name, choices, text in ADVANCED:
            self.adv[key] = tk.StringVar(value=next(iter(choices))) if choices else tk.BooleanVar()
            if choices:
                ttk.Label(p, text=name, style="Panel.TLabel").grid(row=row, column=0, sticky="w")
                ttk.Combobox(p, textvariable=self.adv[key], values=list(choices), state="readonly", width=9).grid(
                    row=row, column=1, sticky="e")
            else:
                ttk.Checkbutton(p, text=" " + name, variable=self.adv[key], style="Panel.TCheckbutton").grid(row=row, column=0, columnspan=2, sticky="w")
            note(text)
            row += 2
        ttk.Label(p, text="Match look to a clip", style="Panel.TLabel").grid(row=row, column=0, sticky="w")
        b = ttk.Frame(p, style="Panel.TFrame")
        b.grid(row=row, column=1, sticky="e")
        ttk.Button(b, text="Choose…", command=self.choose_look).pack(side="left")
        ttk.Button(b, text="Clear", command=lambda: self.look.set("")).pack(side="left", padx=(4, 0))
        note("Matches colour and exposure of every clip to the one you pick. That clip itself is left as it is.")
        self.look_name = ttk.Label(p, wraplength=295 * k, style="Panel.TLabel")
        self.look_name.grid(row=row + 2, column=0, columnspan=2, sticky="w")

    def toggle_advanced(self):
        if self.panel.winfo_manager():
            self.panel.grid_forget()
        else:
            self.panel.grid(row=self.panel_row, column=0, columnspan=2, sticky="ew")
            self.update_idletasks()
            page = self.page.bbox("all")
            self.page.yview_moveto(self.advanced_button.winfo_y() / page[3])
        self.sync()

    def choose_look(self):
        if p := filedialog.askopenfilename(title="Clip with the look to match"):
            self.look.set(p)

    def advanced(self):
        """Values for Settings."""
        d = {key: choices[self.adv[key].get()] if choices else self.adv[key].get() for key, _, choices, _ in ADVANCED}
        return {**d, "look": Path(self.look.get()) if self.look.get() else None}

    # Settings: the last ones are remembered; presets are named copies; one preset can be what the window opens with.
    def state(self):
        return {"rate": self.rate.get(), "custom": self.custom.get(), "slow": self.slow.get(),
                "upscale": self.upscale.get(), "upscaler": self.upscaler.get(), "codec": self.codec.get(),
                "folder": self.folder.get(), "sensitivity": self.sens.get(), "look": self.look.get(),
                **{k: v.get() for k, v in self.adv.items()}}

    def set_state(self, d):
        for key, box in (("rate", self.rate), ("slow", self.slow), ("upscale", self.upscale),
                         ("upscaler", self.upscaler), ("codec", self.codec), ("sensitivity", self.sens)):
            if d.get(key) in box["values"]:
                box.set(d[key])
        self.custom.set(d.get("custom", self.custom.get()))
        self.folder.set(d.get("folder", self.folder.get()))
        d = complete(d)
        self.look.set(d["look"])
        for key, _, choices, _ in ADVANCED:
            if not choices or d[key] in choices:
                self.adv[key].set(d[key])
        self.sync()

    def refresh_presets(self):
        names = sorted(self.prefs["presets"], key=str.lower)
        self.preset["values"] = names
        now = next((n for n in names if complete(self.prefs["presets"][n]) == self.state()), "")
        self.preset.set(now)
        self.start_with.set(bool(now) and self.prefs.get("start") == now)

    def use_preset(self):
        self.set_state(self.prefs["presets"][self.preset.get()])
        self.refresh_presets()

    def save_preset(self):
        name = simpledialog.askstring("Save preset", "Name for these settings (an existing name is replaced):",
                                      initialvalue=self.preset.get(), parent=self)
        if name and name.strip():
            self.prefs["presets"][name.strip()] = self.state()
            save_prefs(self.prefs)
            self.refresh_presets()

    def delete_preset(self):
        name = self.preset.get()
        if name in self.prefs["presets"] and messagebox.askyesno("TrueCadence", f"Delete the preset “{name}”?"):
            del self.prefs["presets"][name]
            if self.prefs.get("start") == name:
                self.prefs["start"] = None
            save_prefs(self.prefs)
            self.refresh_presets()

    def set_start(self):
        name = self.preset.get()
        if not name:
            self.start_with.set(False)
            messagebox.showinfo("TrueCadence", "Pick or save a preset first.")
            return
        self.prefs["start"] = name if self.start_with.get() else None
        save_prefs(self.prefs)

    def close(self):
        if self.closing:
            return
        if self.worker:
            if not messagebox.askyesno(
                    "Rendering in progress",
                    "TrueCadence can't close while a clip is rendering.\n\nTerminate the render and close? The unfinished "
                    "file is deleted; clips already finished are kept.", icon="warning", default="no", parent=self):
                return
            self.stop = self.closing = True
            self.go.config(text="Stopping…", state="disabled")
            self.finish_close(150)
            return
        self.closing = True
        self.finish_close(0)

    def finish_close(self, tries):
        """Wait for the render to stop and delete its unfinished file (15 s at most: a model download can't be stopped)."""
        if self.worker and self.worker.is_alive() and tries:
            self.after(100, self.finish_close, tries - 1)
            return
        self.prefs["last"] = self.state()
        save_prefs(self.prefs)
        self.todo.put(None)
        self.analyser.join(3)
        self.view.stop()
        self.destroy()

    def folder_label_var(self):
        self._fl = tk.StringVar()
        self.folder.trace_add("write", lambda *_: self._fl.set(self.folder.get() or "Next to each original (…_truecadence)"))
        self._fl.set("Next to each original (…_truecadence)")
        return self._fl

    def sync(self):
        if hasattr(self, "prefs"):
            self.refresh_presets()
            self.show_analysis()  # the sensitivity may have changed
        on = sum(bool(v) for k, v in self.advanced().items() if k != "gauge")
        self.advanced_button.config(text=("▾ " if self.panel.winfo_manager() else "▸ ") + "Advanced" + (f" ({on} on)" if on else ""))
        self.look_name.config(text=Path(self.look.get()).name if self.look.get() else "")
        custom = self.rate.get() == "Custom…"
        for w in (self.custom_entry, self.custom_label):
            (w.pack(side="left", padx=4) if custom else w.pack_forget())
        up = self.upscale.get() != "Off"
        (self.upscaler.pack(side="left", padx=6) if up else self.upscaler.pack_forget())
        self.note.config(text=f"{UPSCALER_NOTES[UPSCALERS[self.upscaler.get()]]} {TIP}" if up else "")

    def add(self):
        for p in filedialog.askopenfilenames(title="Add clips", filetypes=[
                ("Video", " ".join("*" + e for e in VIDEO)), ("All files", "*.*")]):
            self.add_clip(str(Path(p)))

    def add_clip(self, p):
        if not self.clips.exists(p):
            self.clips.insert("", "end", iid=p, text=" " + Path(p).name)
            self.marks(p)
            self.todo.put(p)
            self.show_analysis()

    def remove(self):
        for clip in self.clips.selection():
            for known in (self.by_hand, self.analyses, self.outputs, self.timings, self.rendering, self.results, self.real):
                known.pop(clip, None)
            self.clips.delete(clip)
        self.show_analysis()

    def install_resolve(self):
        from truecadence.resolve import install
        try:
            path = install()
        except Exception as e:  # shown to the user
            messagebox.showerror("TrueCadence", f"Could not install the Resolve script: {e}")
            return
        self.say(f"Resolve script installed: {path}")
        messagebox.showinfo("TrueCadence", "Installed. In DaVinci Resolve: Workspace > Scripts > TrueCadence.\n"
                                           "Restart Resolve if it was open. Install again if you move TrueCadence.")

    def choose(self):
        d = filedialog.askdirectory(title="Save results to")
        if d:
            self.folder.set(d)

    def settings(self):
        r = self.rate.get()
        fps = None
        if self.look.get() and not Path(self.look.get()).is_file():
            raise ValueError("The clip chosen under Match look can't be found.")
        if r == "Custom…":
            fps = float(self.custom.get().replace(",", "."))
            if not 1 <= fps <= 240:
                raise ValueError("Custom frame rate must be between 1 and 240.")
        elif r != RATES[0]:
            fps = float(r)
        codec = list(CODECS)[self.codec.current()]
        up = {"Off": 1, "2×": 2, "4×": 4}[self.upscale.get()]
        return Settings(out_fps=fps, slow=[1, 2, 4, 1][self.slow.current()], conform=self.slow.current() == 3, upscale=up,
                        upscaler=UPSCALERS[self.upscaler.get()], codec=codec,
                        folder=Path(self.folder.get()) if self.folder.get() else None,
                        sensitivity=SENS[self.sens.current()], **self.advanced())

    def review(self):
        """New frames that may ghost: look at each, tick where the nearest real frame should be used, render again."""
        sel = list(self.clips.selection())
        clip = next((c for c in sel + list(self.results) if c in self.results and self.results[c].risky), None)
        if clip is None or self.worker:
            return
        risky, chosen = self.results[clip].risky, self.real.get(clip, set())
        w = tk.Toplevel(self, bg=theme.BG)
        theme.dark_title(w)
        w.title(f"Frames to check: {Path(clip).name}")
        ttk.Label(w, wraplength=620, text="New frames that may ghost. Click a line to see the frame and to mark it: at marked "
                                          "lines the nearest real frame is used in the next render.").pack(padx=10, pady=8, anchor="w")
        row = ttk.Frame(w)
        row.pack(padx=10, fill="both", expand=True)
        box = tk.Listbox(row, selectmode="multiple", exportselection=False, width=26, height=14, bg=theme.PANEL, fg=theme.INK, selectbackground=theme.JADE_DARK,
                         selectforeground="#ffffff", highlightthickness=0, borderwidth=0)
        bar = ttk.Scrollbar(row, command=box.yview)
        box.config(yscrollcommand=bar.set)
        box.pack(side="left", fill="y")
        bar.pack(side="left", fill="y")
        pic = ttk.Label(row)
        pic.pack(side="left", padx=10)
        for i, (_, at, score, _) in enumerate(risky):
            box.insert("end", f"Frame {at:.1f}   {score * 100:.1f}% unsure")
            if at in chosen:
                box.selection_set(i)

        def show(i):
            pic.image = tk.PhotoImage(data=risky[i][3])
            pic.config(image=pic.image)
        box.bind("<ButtonRelease-1>", lambda e: show(box.nearest(e.y)))
        box.bind("<KeyRelease>", lambda e: show(box.index("active")))
        show(0)

        def again():
            # Choices on this list replace the old ones; the next render lists the marked frames again.
            self.real[clip] = {risky[i][1] for i in box.curselection()}
            w.destroy()
            self.start([clip])
        b = ttk.Frame(w)
        b.pack(padx=10, pady=10, fill="x")
        ttk.Button(b, text="Mark all", command=lambda: box.selection_set(0, "end")).pack(side="left")
        ttk.Button(b, text="Clear", command=lambda: box.selection_clear(0, "end")).pack(side="left", padx=4)
        ttk.Button(b, text="Render again with these", command=again).pack(side="right")
        self.review_window = w

    def start(self, clips=None, section=None):
        if self.worker:
            self.stop = True
            self.go.config(text="Stopping…")
            return
        clips = clips or list(self.clips.selection() or self.clips.get_children())  # none selected = all of them
        if not clips:
            messagebox.showinfo("TrueCadence", "Add a clip first.")
            return
        try:
            s = self.settings()
            self.prefs["last"] = self.state()
            save_prefs(self.prefs)
        except ValueError as e:
            messagebox.showerror("TrueCadence", str(e))
            return
        self.stop = False
        self.go.config(text="Stop")
        self.worker = threading.Thread(target=self.run, args=(clips, s, section), daemon=True)
        self.worker.start()

    def run(self, clips, s, section=None):
        done = 0
        for n, c in enumerate(clips):
            try:
                def prog(stage, p, n=n, c=c):
                    self.events.put(("state", (c, f"{'Testing' if section else 'Rendering'}… {0.15 * p if stage == 'analyse' else 0.15 + 0.85 * p:.0%}")))
                    self.events.put(("bar", (n + (0.15 * p if stage == "analyse" else 0.15 + 0.85 * p)) / len(clips)))
                one = replace(s, real_frames=tuple(self.real.get(c, ())), **self.hand(c))
                if section:
                    one = replace(one, section=section)
                r = process(c, one, prog, lambda m: self.events.put(("log", m)), lambda: self.stop,
                            analysis=self.known(c))
                done += 1
                self.events.put(("test" if section else "result", (c, r, one)))
            except Exception as e:  # shown to the user; next clip goes on
                self.events.put(("log", f"{Path(c).name}: {e}"))
                self.events.put(("state", (c, None if self.stop else "Failed: see the messages")))
            if self.stop:
                break
        self.events.put(("done", None if self.stop or section else (done, len(clips))))

    def pump(self):
        while not self.events.empty():
            kind, v = self.events.get()
            if kind == "bar":
                self.bar["value"] = v
            elif kind == "log":
                self.say(v)
            elif kind == "state":
                self.rendering[v[0]] = v[1]
                self.show_analysis()
            elif kind == "reading":
                self.now = v
                self.show_analysis()
            elif kind == "analysed":
                self.now = None
                if v[0] in self.by_hand:  # still in the list
                    self.analyses[v[0]] = v[1]
                self.show_analysis()
            elif kind in ("result", "test"):
                self.finished(kind, *v)
            else:
                self.worker = None
                self.check.config(state="normal" if any(r.risky for r in self.results.values()) else "disabled")
                if v and self.focus_displayof() is None:  # the window isn't in front: say it's done
                    notify(f"{v[0]} of {v[1]} clips done")
                    self.bell()
                self.bar["value"] = 0
                self.show_analysis()
        self.after(100, self.pump)

    def finished(self, kind, clip, r, s):
        if clip not in self.by_hand:
            return
        self.analyses[clip] = (stamp(clip), r.analysis)
        self.rendering[clip] = "Test ready" if kind == "test" else "Done"
        if kind == "result":
            self.results[clip] = r
        mine = self.outputs.setdefault(clip, [])
        label = {1: "", 2: " · ½ speed", 4: " · ¼ speed"}[s.slow]
        label = f"{r.fps:.5g} fps{label}" + (f" · {s.upscaler} {s.upscale}×" if s.upscale > 1 else "")
        n = sum(name.startswith("Test") for name, _ in mine) + 1
        name = f"Test {n}: {label} · from {r.start:.1f} s" if kind == "test" else f"Render: {label} · {r.output.name}"
        mine.append((name, r))
        if kind == "test":  # shown next to the original
            self.clips.selection_set([clip])
        self.show_analysis()
        if self.view.clip == clip:
            self.view.choose(name)
            if kind == "test":
                self.view.play()

    def say(self, m):
        self.log.config(state="normal")
        self.log.insert("end", m + "\n")
        self.log.see("end")
        self.log.config(state="disabled")


def stamp(path):
    """Changes when the file does."""
    try:
        s = os.stat(path)
        return s.st_mtime_ns, s.st_size
    except OSError:
        return None


def complete(saved):
    """Saved settings, with Advanced off where they are from before it existed."""
    return {"look": "", **{k: next(iter(c)) if c else False for k, _, c, _ in ADVANCED}, **saved}


def open_file(path):
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], stderr=subprocess.DEVNULL)


def notify(text):
    """System notice that the batch is finished (macOS, Linux; on Windows the bell and the taskbar do it)."""
    cmd = (["osascript", "-e", f'display notification "{text}" with title "TrueCadence" sound name "Glass"']
           if sys.platform == "darwin" else ["notify-send", "TrueCadence", text])
    if sys.platform != "win32" and shutil.which(cmd[0]):
        subprocess.Popen(cmd, stderr=subprocess.DEVNULL)


def load_prefs():
    try:
        p = json.loads(PREFS.read_text())
    except (OSError, ValueError):
        p = {}
    return {"last": p.get("last", {}), "presets": p.get("presets", {}), "start": p.get("start")}


def save_prefs(p):
    tmp = PREFS.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=1, ensure_ascii=False))
    tmp.replace(PREFS)  # never leave a half-written file


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-psn"):  # arguments: run as the command line tool
        from truecadence.__main__ import main
        main()
    else:
        App().mainloop()
