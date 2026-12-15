"""TrueCadence window: add clips, pick frame rate / upscale / format, render. Models download on first use."""
import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from truecadence import models
from truecadence.media import CODECS
from truecadence.render import Settings, device, process

RATES = ["Same as source", "24", "25", "30", "48", "50", "60", "Custom…"]
UPSCALERS = {"SPAN": "span", "Nomos2": "nomos"}
UPSCALER_NOTES = {
    "span": "SPAN: fast. Works at 2× and 4×.",
    "nomos": "Nomos2: slower than SPAN. Works at 4× (2× is made from 4×).",
}
SENS = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0]
SENS_LABELS = ["0.5×", "0.75×", "Default", "1.25×", "1.5×", "1.75×", "2×", "2.5×", "3×", "4×"]
PREFS = models.models_dir().parent / "truecadence_settings.json"  # last settings, presets, start preset
TIP = "Each upscaler draws detail its own way: try them on a short piece of your clip and keep the one that suits it."


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TrueCadence")
        self.minsize(620, 520)
        self.events = queue.Queue()
        self.stop = False
        self.closing = False
        self.worker = None

        pad = dict(padx=10, pady=4)
        f = ttk.Frame(self, padding=10)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Clips").grid(row=0, column=0, sticky="nw", **pad)
        self.clips = tk.Listbox(f, height=6, selectmode="extended")
        self.clips.grid(row=0, column=1, sticky="nsew", **pad)
        b = ttk.Frame(f)
        b.grid(row=0, column=2, sticky="n")
        ttk.Button(b, text="Add…", command=self.add).pack(fill="x")
        ttk.Button(b, text="Remove", command=self.remove).pack(fill="x", pady=4)

        ttk.Label(f, text="Frame rate").grid(row=1, column=0, sticky="w", **pad)
        r = ttk.Frame(f)
        r.grid(row=1, column=1, sticky="w", **pad)
        self.rate = ttk.Combobox(r, values=RATES, state="readonly", width=16)
        self.rate.current(0)
        self.rate.pack(side="left")
        self.custom = tk.StringVar(value="120")
        self.custom_entry = ttk.Entry(r, textvariable=self.custom, width=8)
        self.custom_label = ttk.Label(r, text="fps (1–240)")
        self.rate.bind("<<ComboboxSelected>>", lambda e: self.sync())

        ttk.Label(f, text="Slow motion").grid(row=2, column=0, sticky="w", **pad)
        self.slow = ttk.Combobox(f, values=["Off", "½ speed", "¼ speed"], state="readonly", width=16)
        self.slow.current(0)
        self.slow.grid(row=2, column=1, sticky="w", **pad)

        ttk.Label(f, text="AI upscale").grid(row=3, column=0, sticky="w", **pad)
        u = ttk.Frame(f)
        u.grid(row=3, column=1, sticky="w", **pad)
        self.upscale = ttk.Combobox(u, values=["Off", "2×", "4×"], state="readonly", width=8)
        self.upscale.current(0)
        self.upscale.pack(side="left")
        self.upscaler = ttk.Combobox(u, values=list(UPSCALERS), state="readonly", width=10)
        self.upscaler.current(0)
        for w in (self.upscale, self.upscaler):
            w.bind("<<ComboboxSelected>>", lambda e: self.sync())
        self.note = ttk.Label(f, wraplength=440, foreground="gray")
        self.note.grid(row=4, column=1, columnspan=2, sticky="w", padx=10)

        ttk.Label(f, text="Format").grid(row=5, column=0, sticky="w", **pad)
        self.codec = ttk.Combobox(f, values=[v[0] for v in CODECS.values()], state="readonly", width=36)
        self.codec.current(1)
        self.codec.grid(row=5, column=1, sticky="w", **pad)

        ttk.Label(f, text="Save to").grid(row=6, column=0, sticky="w", **pad)
        self.folder = tk.StringVar(value="")
        o = ttk.Frame(f)
        o.grid(row=6, column=1, columnspan=2, sticky="ew", **pad)
        ttk.Label(o, textvariable=self.folder_label_var()).pack(side="left")
        ttk.Button(o, text="Choose…", command=self.choose).pack(side="right")

        ttk.Label(f, text="Sensitivity").grid(row=7, column=0, sticky="w", **pad)
        self.sens = ttk.Combobox(f, values=SENS_LABELS, state="readonly", width=16)
        self.sens.current(2)
        self.sens.grid(row=7, column=1, sticky="w", **pad)
        ttk.Label(f, text="Higher finds smaller repeats and timing slips; lower fixes only obvious ones.",
                  foreground="gray").grid(row=8, column=1, columnspan=2, sticky="w", padx=10)

        ttk.Label(f, text="Preset").grid(row=9, column=0, sticky="w", **pad)
        pr = ttk.Frame(f)
        pr.grid(row=9, column=1, columnspan=2, sticky="w", **pad)
        self.preset = ttk.Combobox(pr, state="readonly", width=20)
        self.preset.pack(side="left")
        self.preset.bind("<<ComboboxSelected>>", lambda e: self.use_preset())
        ttk.Button(pr, text="Save as…", command=self.save_preset).pack(side="left", padx=4)
        ttk.Button(pr, text="Delete", command=self.delete_preset).pack(side="left")
        self.start_with = tk.BooleanVar()
        ttk.Checkbutton(pr, text="Open with this preset", variable=self.start_with,
                        command=self.set_start).pack(side="left", padx=8)

        g = ttk.Frame(f)
        g.grid(row=12, column=1, columnspan=2, sticky="ew", **pad)
        self.go = ttk.Button(g, text="Render", command=self.start)  # the selected clips, or all when none is selected
        self.go.pack(side="left")
        ttk.Button(g, text="Install DaVinci Resolve script", command=self.install_resolve).pack(side="right")
        self.bar = ttk.Progressbar(f, maximum=1.0)
        self.bar.grid(row=13, column=0, columnspan=3, sticky="ew", **pad)
        self.log = tk.Text(f, height=8, state="disabled", wrap="word")
        self.log.grid(row=14, column=0, columnspan=3, sticky="nsew", **pad)
        f.rowconfigure(14, weight=1)

        dev = device().type
        self.say({"cuda": "Using the NVIDIA GPU.", "mps": "Using the Apple GPU.",
                  "cpu": "No supported GPU found: running on the CPU (slow, mostly for upscaling)."}[dev])
        if models.missing():
            self.say(f"AI models are downloaded on first use into {models.models_dir()}")
        for w in (self.slow, self.codec, self.sens):
            w.bind("<<ComboboxSelected>>", lambda e: self.sync())
        self.folder.trace_add("write", lambda *_: self.sync())
        self.prefs = load_prefs()
        start = self.prefs["presets"].get(self.prefs.get("start"))
        self.set_state(start if start is not None else self.prefs["last"])
        self.refresh_presets()
        self.protocol("WM_DELETE_WINDOW", self.close)
        if self.tk.call("tk", "windowingsystem") == "aqua":
            self.createcommand("::tk::mac::Quit", self.close)  # Cmd-Q doesn't go through the window's close button
        self.after(100, self.pump)

    # Settings: the last ones are remembered; presets are named copies; one preset can be what the window opens with.
    def state(self):
        return {"rate": self.rate.get(), "custom": self.custom.get(), "slow": self.slow.get(),
                "upscale": self.upscale.get(), "upscaler": self.upscaler.get(), "codec": self.codec.get(),
                "folder": self.folder.get(), "sensitivity": self.sens.get()}

    def set_state(self, d):
        for key, box in (("rate", self.rate), ("slow", self.slow), ("upscale", self.upscale),
                         ("upscaler", self.upscaler), ("codec", self.codec), ("sensitivity", self.sens)):
            if d.get(key) in box["values"]:
                box.set(d[key])
        self.custom.set(d.get("custom", self.custom.get()))
        self.folder.set(d.get("folder", self.folder.get()))
        self.sync()

    def refresh_presets(self):
        names = sorted(self.prefs["presets"], key=str.lower)
        self.preset["values"] = names
        now = next((n for n in names if self.prefs["presets"][n] == self.state()), "")
        self.preset.set(now)
        self.start_with.set(bool(now) and self.prefs.get("start") == now)

    def use_preset(self):
        self.set_state(self.prefs["presets"][self.preset.get()])
        self.refresh_presets()

    def save_preset(self):
        from tkinter import simpledialog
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
        self.finish_close(0)

    def finish_close(self, tries):
        """Wait for the render to stop and delete its unfinished file (15 s at most: a model download can't be stopped)."""
        if self.worker and self.worker.is_alive() and tries:
            self.after(100, self.finish_close, tries - 1)
            return
        self.prefs["last"] = self.state()
        save_prefs(self.prefs)
        self.destroy()

    def folder_label_var(self):
        self._fl = tk.StringVar()
        self.folder.trace_add("write", lambda *_: self._fl.set(self.folder.get() or "Next to each original (…_truecadence)"))
        self._fl.set("Next to each original (…_truecadence)")
        return self._fl

    def sync(self):
        if hasattr(self, "prefs"):
            self.refresh_presets()
        custom = self.rate.get() == "Custom…"
        for w in (self.custom_entry, self.custom_label):
            (w.pack(side="left", padx=4) if custom else w.pack_forget())
        up = self.upscale.get() != "Off"
        (self.upscaler.pack(side="left", padx=6) if up else self.upscaler.pack_forget())
        self.note.config(text=f"{UPSCALER_NOTES[UPSCALERS[self.upscaler.get()]]} {TIP}" if up else "")

    def add(self):
        for p in filedialog.askopenfilenames(title="Add clips", filetypes=[
                ("Video", "*.mp4 *.mov *.mkv *.avi *.m4v *.webm *.mxf"), ("All files", "*.*")]):
            self.clips.insert("end", p)

    def remove(self):
        for i in reversed(self.clips.curselection()):
            self.clips.delete(i)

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
        if r == "Custom…":
            fps = float(self.custom.get().replace(",", "."))
            if not 1 <= fps <= 240:
                raise ValueError("Custom frame rate must be between 1 and 240.")
        elif r != RATES[0]:
            fps = float(r)
        codec = list(CODECS)[self.codec.current()]
        up = {"Off": 1, "2×": 2, "4×": 4}[self.upscale.get()]
        return Settings(out_fps=fps, slow=[1, 2, 4][self.slow.current()], upscale=up,
                        upscaler=UPSCALERS[self.upscaler.get()], codec=codec,
                        folder=Path(self.folder.get()) if self.folder.get() else None,
                        sensitivity=SENS[self.sens.current()])

    def start(self):
        if self.worker:
            self.stop = True
            self.go.config(text="Stopping…")
            return
        sel = self.clips.curselection()  # selected clips only; none selected = all of them
        clips = [self.clips.get(i) for i in sel] if sel else list(self.clips.get(0, "end"))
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
        self.worker = threading.Thread(target=self.run, args=(clips, s), daemon=True)
        self.worker.start()

    def run(self, clips, s):
        for n, c in enumerate(clips):
            try:
                def prog(stage, p, n=n):
                    self.events.put(("bar", (n + (0.15 * p if stage == "analyse" else 0.15 + 0.85 * p)) / len(clips)))
                process(c, s, prog, lambda m: self.events.put(("log", m)), lambda: self.stop)
            except Exception as e:  # shown to the user; next clip goes on
                self.events.put(("log", f"{Path(c).name}: {e}"))
            if self.stop:
                break
        self.events.put(("done", None))

    def pump(self):
        while not self.events.empty():
            kind, v = self.events.get()
            if kind == "bar":
                self.bar["value"] = v
            elif kind == "log":
                self.say(v)
            else:
                self.worker = None
                self.go.config(text="Render")
                self.bar["value"] = 0
        self.after(100, self.pump)

    def say(self, m):
        self.log.config(state="normal")
        self.log.insert("end", m + "\n")
        self.log.see("end")
        self.log.config(state="disabled")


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
    import sys
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-psn"):  # arguments: run as the command line tool
        from truecadence.__main__ import main
        main()
    else:
        App().mainloop()
