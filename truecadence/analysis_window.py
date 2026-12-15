"""The main part of the window: what was found in a clip, motion per frame as a graph, a player that compares the original with
tests and renders, and marks by hand."""
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import numpy as np

from .media import viewer_frames
from .theme import BG, DIM, FIELD, INK, PANEL

REPEAT, SLIP, GLITCH, CUT, RISK = "#22b68a", "#b5f2dc", "#ff9f2e", "#7db4ff", "#ff5a52"
MARKS = ("keep", "cuts", "no_cuts", "repeats")  # frame marks by hand; "rebuild" holds (first, last) boxes


def no_marks():
    return {"rebuild": [], **{k: set() for k in MARKS}}


def fit(info, w, h):
    """Even size for the picture inside w x h, 960 x 540 at most."""
    k = min(max(160, min(w, 960)) / info.width, max(90, min(h, 540)) / info.height)
    return max(2, int(info.width * k) // 2 * 2), max(2, int(info.height * k) // 2 * 2)


class Feed(threading.Thread):
    """Reads viewer pictures ahead of the window. count=1: one still."""

    def __init__(self, info, at, size, rate, result, count=None):
        super().__init__(daemon=True)
        self.out, self.stopped = queue.Queue(8), False
        self.at, self.size, self.rate, self.double, self.still = at, size, rate, result is not None, count == 1
        self.speed = result.speed if result else 1.0
        self.open = lambda: viewer_frames(info, at, *size, rate, result, count)
        self.start()

    def run(self):
        r = None
        try:
            r = self.open()
            while not self.stopped and (b := r.read()) is not None:
                self.put(b)
        except Exception:  # unreadable file: the graph still works
            pass
        finally:
            if r:
                r.close()
            self.put(None)

    def put(self, b):
        while not self.stopped:
            try:
                return self.out.put(b, timeout=0.2)
            except queue.Full:
                pass


def counts(t, marks):
    """(number, what, colour) for everything the analysis found; frames rebuilt by hand are not findings."""
    hand = {k for p, q in marks["rebuild"] for k in range(p + 1, q)}
    return ([(len(hand), "rebuilt by hand", RISK)] if hand else []) + [
            (len(set(t.duplicates) - hand), "repeated frames", REPEAT), (len(t.retimed), "mistimed frames & jumps", SLIP),
            (len(t.glitches), "glitch frames", GLITCH), (len(t.cuts), "scene cuts", CUT),
            (len(t.holds), "deliberate holds kept", DIM)]


def add_box(boxes, lo, hi):
    """Rebuild boxes (first, last frame) with one more; boxes it touches become part of it."""
    rest = []
    for a, b in boxes:
        if a < hi and lo < b:
            lo, hi = min(a, lo), max(b, hi)
        else:
            rest.append((a, b))
    return sorted(rest + [(lo, hi)])


class AnalysisView(tk.Frame):
    """app: the window. It owns the analyses and the marks: app.current(), known(clip), timing(clip), marks(clip),
    marked(clip), risky(clip), shown(clip): [(name, render.Result)]."""

    def __init__(self, app):
        super().__init__(app, bg=BG)
        k = app.k
        self.app, self.clip, self.a, self.t = app, None, None, None
        self.feed = self.frame = self.began = None  # what is being read, the picture on show, when playing began
        self.boxing = False  # the next drag on the graph marks a stretch to rebuild (else it moves the playhead)
        self.split = 0.5  # where the picture changes from the original to the result
        self.at, self.left, self.span, self.drag = 0, 0.0, 1.0, None  # playhead; what the graph shows, as parts of the clip

        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=14 * k, pady=(10 * k, 6 * k))
        self.head = tk.Label(top, bg=BG, fg=INK, anchor="w", font=app.fonts["title"])
        self.head.pack(fill="x")
        self.facts = tk.Label(top, bg=BG, fg=DIM, anchor="w")
        self.facts.pack(fill="x")
        self.found = tk.Frame(top, bg=BG)
        self.found.pack(fill="x", pady=(4 * k, 0))
        # Packed from the bottom up, so a small window takes the room from the picture and not from the controls.
        b = ttk.Frame(self)
        b.pack(side="bottom", fill="x", padx=14 * k, pady=8 * k)
        ttk.Button(b, text="◀ Previous", command=lambda: self.problem(-1)).pack(side="left")
        ttk.Button(b, text="Next problem ▶", command=lambda: self.problem(1)).pack(side="left", padx=6 * k)
        self.leave = ttk.Button(b, command=lambda: self.toggle("keep", self.at))
        self.leave.pack(side="left", padx=6 * k)
        self.arm = ttk.Button(b, text="Rebuild a stretch", command=self.arm_box)
        self.arm.pack(side="left", padx=(0, 6 * k))
        self.clear_button = ttk.Button(b, text="Clear marks", command=self.clear)
        self.clear_button.pack(side="left")
        ttk.Button(b, text="?", command=self.help).pack(side="right", padx=(6 * k, 0))
        ttk.Button(b, text="Show all", command=lambda: self.zoom(1e9, 0.5)).pack(side="right")
        ttk.Button(b, text="Zoom", command=lambda: self.zoom(0.5, None)).pack(side="right", padx=6 * k)
        self.scroll = ttk.Scrollbar(self, orient="horizontal", command=self.scrolled)
        self.scroll.pack(side="bottom", fill="x", padx=14 * k)
        self.graph = tk.Canvas(self, height=150 * k, bg=PANEL, highlightthickness=0, takefocus=1)
        self.bind("<Configure>", lambda e: e.widget is self and self.graph.config(  # a short window: more room for the picture
            height=min(150 * k, max(80 * k, e.height * 0.2))))
        self.graph.pack(side="bottom", fill="x", padx=14 * k)
        self.info = tk.Label(self, bg=BG, fg=DIM, anchor="w")
        self.info.pack(side="bottom", fill="x", padx=14 * k, pady=4 * k)
        v = ttk.Frame(self)
        v.pack(side="bottom", fill="x", padx=14 * k, pady=(8 * k, 0))
        self.play_button = ttk.Button(v, text="Play", width=6, command=self.play)
        self.play_button.pack(side="left")
        self.repeat = tk.BooleanVar(value=True)
        ttk.Checkbutton(v, text=" Loop", variable=self.repeat).pack(side="left", padx=10 * k)
        ttk.Label(v, text="Compare with").pack(side="left", padx=(6 * k, 6 * k))
        self.test_button = ttk.Button(v, text="Test 3 seconds from here", command=lambda: self.app.test_from(self.clip, self.at))
        self.test_button.pack(side="right")
        ttk.Button(v, text="Open in player", command=self.open_result).pack(side="right", padx=6 * k)
        self.showing = ttk.Combobox(v, state="readonly", width=20)
        self.showing.pack(side="left", fill="x", expand=True)
        self.showing.bind("<<ComboboxSelected>>", lambda e: self.choose())
        self.pic = tk.Canvas(self, bg=BG, highlightthickness=0, height=180 * k, takefocus=1)
        self.pic.pack(fill="both", expand=True)
        self.pic.bind("<Button-1>", self.move_split)
        self.pic.bind("<B1-Motion>", self.move_split)
        self.pic.bind("<Configure>", lambda e: self.resized())
        self.resizing = None

        g = self.graph
        g.bind("<Configure>", lambda e: self.draw())
        g.bind("<Button-1>", self.press)
        g.bind("<B1-Motion>", self.dragged)
        g.bind("<ButtonRelease-1>", self.release)
        for right in ("<Button-2>", "<Button-3>"):  # macOS calls the right button 2
            g.bind(right, self.menu)
        g.bind("<MouseWheel>", lambda e: self.zoom(0.8 if e.delta > 0 else 1.25, e.x / g.winfo_width()))
        g.bind("<Button-4>", lambda e: self.zoom(0.8, e.x / g.winfo_width()))  # wheel on Linux
        g.bind("<Button-5>", lambda e: self.zoom(1.25, e.x / g.winfo_width()))
        app.bind("<Left>", lambda e: self.key(e, lambda: self.go(self.at - 1)))
        app.bind("<Right>", lambda e: self.key(e, lambda: self.go(self.at + 1)))
        app.bind("<space>", lambda e: self.key(e, self.play))
        self.refresh()
        self.poll()

    def key(self, e, do):
        """Keys belong to the control in use, else to the player."""
        if e.widget in (self.winfo_toplevel(), self.graph, self.pic, self.app.clips):
            do()

    def help(self):
        messagebox.showinfo("TrueCadence", (
            "The graph shows how far the picture moves at every frame.\n\n"
            "Click or drag: go to a frame. Arrow keys: step. Space: play.\nWheel: zoom.\n"
            "Rebuild a stretch (or Shift + drag): drag across a jump or a broken bit. Every frame between the first and the last "
            "one is made new.\n"
            "Right-click: correct a frame, remove a box.\n\n"
            "Blue line: scene cut. Dashed line: an AI clip was extended here. Red at the top: new frames of the last render "
            "that may ghost. Green dots: repeated frames. Light dots: mistimed frames.\n\n"
            "Picture: the original is left of the white line, the result right of it. Drag the line."), parent=self)

    def refresh(self):
        """The clip, its analysis, the sensitivity or the marks changed."""
        clip = self.app.current()
        a = self.app.known(clip)
        if clip != self.clip or a is not self.a:
            self.clip, self.a = clip, a
            self.at, self.left, self.span, self.drag = 0, 0.0, 1.0, None
            self.showing.set("")
            self.stop()
            self.frame = None
            self.paint()
        self.t = self.app.timing(clip) if a else None
        self.head.config(text=Path(clip).name if clip else "TrueCadence")
        for w in self.found.winfo_children():
            w.destroy()
        if a:
            i = a.info
            self.facts.config(text=f"{i.width}×{i.height} · {i.fps:.5g} fps · {a.count} frames · {i.color_label}")
            for n, what, colour in counts(self.t, self.app.marks(clip)):
                tk.Label(self.found, bg=BG, fg=colour, text=n, font=self.app.fonts["number"]).pack(side="left")
                tk.Label(self.found, bg=BG, fg=DIM, text=what).pack(side="left", padx=(4, 14))
        else:
            self.facts.config(text=self.app.progress_text(clip) if clip else "Fixes uneven motion, converts frame rates, upscales.")
        names = ["Original only"] + [name for name, _ in self.app.shown(clip)]
        self.showing["values"] = names
        if self.showing.get() not in names:
            self.showing.set(names[0])
        if a and not self.frame and not self.feed:
            self.still()
        self.describe()
        self.draw()

    # Graph

    def x(self, frame):
        return (frame / (self.a.count - 1) - self.left) / self.span * self.graph.winfo_width()

    def frame_at(self, x):
        f = (x / max(1, self.graph.winfo_width()) * self.span + self.left) * (self.a.count - 1)
        return min(self.a.count - 1, max(0, round(f)))

    def draw(self):
        g = self.graph
        g.delete("all")
        self.scroll.set(self.left, self.left + self.span)
        if not self.a:
            return
        a, t, n, w, h = self.a, self.t, self.a.count, g.winfo_width(), g.winfo_height()
        top = max(0.5, sorted(a.step)[min(n - 1, int(n * 0.98))] * 1.15)
        x = self.x
        y = lambda k: h - 20 - min(a.step[k], top) / top * (h - 44)
        lo, hi = max(1, int(self.left * (n - 1)) - 1), min(n - 1, int((self.left + self.span) * (n - 1)) + 2)
        marks = self.app.marks(self.clip)
        for p, q in ((0, t.still_head), (n - 1 - t.still_tail, n - 1)):
            if q > p:
                g.create_rectangle(x(p), 0, x(q), h, fill=FIELD, width=0)
        for p, q in marks["rebuild"] + ([self.drag] if self.drag and self.drag[1] - self.drag[0] > 1 else []):
            g.create_rectangle(x(p), 1, x(q), h - 2, fill="#17463d", outline=REPEAT)
            g.create_text((x(p) + x(q)) / 2, 22, fill=INK, text=f"{p}–{q}: {q - p - 1} new")
        for c in t.cuts:
            g.create_line(x(c), 0, x(c), h, fill=CUT, width=2)
        for c in t.seams:
            g.create_line(x(c), 0, x(c), h, fill=SLIP, dash=(4, 4))
        if hi > lo:
            g.create_line(*[v for k in range(lo, hi + 1) for v in (x(k), y(k))], fill=DIM)
        if w / max(1, self.span * (n - 1)) >= 8:  # close enough to tell frames apart
            for k in range(lo, hi + 1):
                g.create_oval(x(k) - 2, y(k) - 2, x(k) + 2, y(k) + 2, fill=DIM, width=0)
        for frames, colour, r in ((t.retimed, SLIP, 3), (t.duplicates, REPEAT, 3), (t.glitches, GLITCH, 5)):
            for k in frames:
                if lo <= k <= hi:
                    g.create_oval(x(k) - r, y(k) - r, x(k) + r, y(k) + r, fill=colour, width=0)
        for k in marks["keep"]:
            g.create_oval(x(k) - 6, y(k) - 6, x(k) + 6, y(k) + 6, outline=INK, width=2)
        for k in self.app.risky(self.clip):
            g.create_line(x(k), 0, x(k), 14, fill=RISK, width=3)
        every = next((e for e in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)
                      if e * w / max(1, self.span * (n - 1)) >= 56), 10000)
        for k in range(lo // every * every, hi + 1, every):
            g.create_text(x(k), h - 8, text=k, fill=DIM)
        g.create_line(x(self.at), 0, x(self.at), h, fill="white", width=2, tags="playhead")

    def show(self, left, span):
        self.span = min(1.0, max(min(1.0, 20 / max(1, (self.a.count if self.a else 2) - 1)), span))  # 20 frames at the closest
        self.left = min(1 - self.span, max(0.0, left))
        self.draw()

    def zoom(self, k, where):
        """where: the point that stays put, as a part of the graph's width (None = the frame on show, put in the middle)."""
        if not self.a:
            return
        if where is None:
            span = self.span * k
            self.show(self.at / (self.a.count - 1) - span / 2, span)
        else:
            old = self.span
            span = min(1.0, max(20 / (self.a.count - 1), old * k))
            self.show(self.left + where * (old - span), span)

    def scrolled(self, how, value, unit=None):
        self.show(float(value) if how == "moveto" else self.left + int(value) * self.span * (0.9 if unit == "pages" else 0.1), self.span)

    # One frame

    def go(self, k, soon=False):
        """soon: the picture follows when the mouse rests a moment, instead of one read per frame passed."""
        if not self.a:
            return
        self.at = min(self.a.count - 1, max(0, k))
        part = self.at / (self.a.count - 1)
        if not self.left <= part <= self.left + self.span:
            self.left = min(1 - self.span, max(0.0, part - self.span / 2))
        self.stop()
        if self.resizing:
            self.after_cancel(self.resizing)
            self.resizing = None
        if soon:
            self.resizing = self.after(60, self.still)
        else:
            self.still()
        self.describe()
        self.draw()

    def describe(self):
        self.leave.config(text="Leave frame as is", state="normal" if self.a else "disabled")
        n = sum(map(len, self.app.marks(self.clip).values())) if self.a else 0
        self.clear_button.config(text=f"Clear marks ({n})" if n else "Clear marks", state="normal" if n else "disabled")
        if not self.a:
            self.info.config(text="")
            return
        k, t, marks = self.at, self.t, self.app.marks(self.clip)
        said = [name for name, there in (
            ("repeated frame, replaced with a new one", k in t.duplicates and not any(p < k < q for p, q in marks["rebuild"])),
            ("rebuilt by hand", any(p < k < q for p, q in marks["rebuild"])), ("mistimed, moved back in time", k in t.retimed),
            ("glitch, rebuilt from its neighbours", k in t.glitches), ("new shot starts here", k in t.cuts),
            ("an AI clip was extended here", k in t.seams), ("left as it is", k in marks["keep"]), ("not a cut", k in marks["no_cuts"])) if there]
        self.info.config(text=f"Frame {k} · {k / self.a.info.fps:.3f} s" + "".join(" · " + s for s in said))
        if k in marks["keep"]:
            self.leave.config(text="Fix this frame again")

    def problem(self, way):
        if self.a:
            t = self.t
            found = [k for k in {*t.duplicates, *t.retimed, *t.glitches, *t.seams} if (k - self.at) * way > 0]
            if found:
                self.go(min(found, key=lambda k: abs(k - self.at)))

    # Picture and player

    def result(self):
        """The chosen test or render, where it covers the playhead."""
        r = dict(self.app.shown(self.clip)).get(self.showing.get())
        here = self.at / self.a.info.fps
        return r if r and r.output.exists() and r.start - 0.5 / self.a.info.fps <= here < r.start + r.frames / r.fps * r.speed else None

    def read(self, count=None):
        self.stop()
        r, info = self.result(), self.a.info
        rate = min(60.0, max(r.fps, info.fps / r.speed) if r else info.fps)
        self.seen = 0
        self.feed = Feed(info, self.at, fit(info, self.pic.winfo_width(), self.pic.winfo_height()), rate, r, count)

    def still(self):
        self.read(1)

    def stop(self):
        if self.feed:
            self.feed.stopped = True
        self.feed = self.began = None
        self.play_button.config(text="Play")

    def play(self):
        if not self.a:
            return
        if self.began is not None:
            self.stop()
            self.still()
            return
        if self.at >= self.a.count - 2:
            self.at = self.first()
        self.read()
        self.began = 0  # the clock starts with the first picture
        self.play_button.config(text="Pause")

    def space(self, e):
        if not isinstance(e.widget, (ttk.Button, ttk.Checkbutton)):  # those use the space bar themselves
            self.play()

    def first(self):
        """Where playing starts over: the start of the test or render on show, else of the clip."""
        r = dict(self.app.shown(self.clip)).get(self.showing.get())
        return min(self.a.count - 1, round(r.start * self.a.info.fps)) if r else 0

    def choose(self, name=None):
        """Show a test or render next to the original."""
        if name:
            self.showing.set(name)
        if self.a:
            self.go(self.at if self.result() or self.showing.get() == "Original only" else self.first())

    def open_result(self):
        r = dict(self.app.shown(self.clip)).get(self.showing.get())
        if r or self.clip:
            self.app.open(r.output if r else self.clip)

    def poll(self):
        f, got, ended = self.feed, None, False
        if f:
            due = int((time.perf_counter() - self.began) * f.rate) + 1 - self.seen if self.began else 1
            for _ in range(due):  # late ones are skipped, so the speed stays right
                try:
                    b = f.out.get_nowait()
                except queue.Empty:
                    break
                if b is None:
                    ended = True
                    break
                got, self.seen = b, self.seen + 1
        if got:
            if self.began == 0:
                self.began = time.perf_counter()
            self.frame = (got, f.size, f.double)
            self.paint()
            if not f.still:
                self.moving(f.at + (self.seen - 1) / f.rate * f.speed * self.a.info.fps)
        if ended:
            again = not f.still and self.seen and self.repeat.get()
            self.stop()
            if again:
                self.at = self.first()
                self.play()
        pause = 30
        if self.began and self.feed:  # until the next picture is due
            pause = int(1000 * (self.began + self.seen / self.feed.rate - time.perf_counter())) + 1
        self.after(max(2, min(30, pause)), self.poll)

    def moving(self, k):
        self.at = min(self.a.count - 1, int(k + 1e-6))
        part = self.at / (self.a.count - 1)
        if self.left <= part <= self.left + self.span:
            self.graph.coords("playhead", self.x(self.at), 0, self.x(self.at), self.graph.winfo_height())
        else:
            self.show(part, self.span)
        self.describe()

    def paint(self):
        c = self.pic
        c.delete("all")
        if not self.frame:
            if not self.clip:
                k, x, y = self.app.k, c.winfo_width() / 2, c.winfo_height() / 2
                h = min(60 * k, y - 4)
                c.create_rectangle(x - 190 * k, y - h, x + 190 * k, y + h, outline=DIM, dash=(6, 5), fill=PANEL)
                c.create_text(x, y - 12 * k, fill=INK, font=self.app.fonts["title"],
                              text="Drop clips or folders here" if self.app.can_drop else "Click to add clips")
                c.create_text(x, y + 16 * k, text="or click to choose files" if self.app.can_drop else "", fill=DIM)
            return
        b, (w, h), double = self.frame
        x0, y0 = (c.winfo_width() - w) // 2, (c.winfo_height() - h) // 2
        if double:
            both = np.frombuffer(b, np.uint8).reshape(2, h, w, 3)
            cut = round(self.split * w)
            b = np.concatenate((both[0, :, :cut], both[1, :, cut:]), 1).tobytes()
        c.image = tk.PhotoImage(data=b"P6 %d %d 255\n" % (w, h) + b)
        c.create_image(x0, y0, anchor="nw", image=c.image)
        if double:
            c.create_line(x0 + cut, y0, x0 + cut, y0 + h, fill="white", width=2)
            for x, side, text in ((x0 + 8, "nw", "Original"), (x0 + w - 8, "ne", self.showing.get().split(":")[0])):
                t = c.create_text(x, y0 + 8, anchor=side, text=text, fill="white")
                c.tag_lower(c.create_rectangle(*[v + d for v, d in zip(c.bbox(t), (-4, -2, 4, 2))], fill=BG, width=0), t)

    def move_split(self, e):
        self.pic.focus_set()
        if not self.clip:
            if str(e.type) == "ButtonPress":
                self.app.add()
            return
        if self.frame and self.frame[2]:
            w = self.frame[1][0]
            self.split = min(1.0, max(0.0, (e.x - (self.pic.winfo_width() - w) / 2) / w))
            self.paint()

    def resized(self):
        self.paint()
        if self.resizing:
            self.after_cancel(self.resizing)
        self.resizing = self.after(200, lambda: self.a and self.began is None and self.still())

    # Marks

    def arm_box(self, on=True):
        self.boxing = on and not self.boxing
        self.arm.config(text="Now drag on the graph" if self.boxing else "Rebuild a stretch")
        self.graph.config(cursor="sb_h_double_arrow" if self.boxing else "")

    def press(self, e):
        self.graph.focus_set()
        if self.a:
            self.boxing = self.boxing or bool(e.state & 1)  # Shift
            self.start = self.frame_at(e.x)
            self.go(self.start)

    def dragged(self, e):
        if self.a:
            k = self.frame_at(e.x)
            if self.boxing:
                self.drag = (min(self.start, k), max(self.start, k))
                self.draw()
            elif k != self.at:
                self.go(k, soon=True)

    def release(self, e):
        drag, self.drag = self.drag, None
        self.arm_box(False)
        if self.a:
            self.draw()
        if self.a and drag and drag[1] - drag[0] > 1 and (drag[1] - drag[0] <= self.a.info.fps or messagebox.askyesno(
                "Rebuild a stretch", f"Replace all {drag[1] - drag[0] - 1} frames between {drag[0]} and {drag[1]} with new ones, made only "
                "from the first and the last frame?\n\nThat is more than a second: the real motion in between is lost.",
                icon="warning", default="no", parent=self)):
            m = self.app.marks(self.clip)
            m["rebuild"] = add_box(m["rebuild"], *drag)
            self.app.marked(self.clip)

    def toggle(self, kind, k):
        """One mark per frame: a new one replaces the old one."""
        if self.a and 0 < k < self.a.count:
            m = self.app.marks(self.clip)
            had = k in m[kind]
            for other in MARKS:
                m[other].discard(k)
            if not had:
                m[kind].add(k)
            self.app.marked(self.clip)

    def remove_box(self, box):
        self.app.marks(self.clip)["rebuild"].remove(box)
        self.app.marked(self.clip)

    def clear(self):
        if self.a:
            self.app.marks(self.clip).update(no_marks())
            self.app.marked(self.clip)

    def menu(self, e):
        if not self.a:
            return
        k = self.frame_at(e.x)
        self.go(k)
        m, marks = tk.Menu(self, tearoff=0), self.app.marks(self.clip)
        if k:
            m.add_command(label=f"Fix frame {k} again" if k in marks["keep"] else f"Leave frame {k} as it is",
                          command=lambda: self.toggle("keep", k))
            kind, text = (("cuts", "Remove my cut here") if k in marks["cuts"] else ("no_cuts", "It is a cut after all")
                          if k in marks["no_cuts"] else ("no_cuts", "Not a cut") if k in self.t.cuts else
                          ("cuts", "New shot starts here"))
            m.add_command(label=text, command=lambda: self.toggle(kind, k))
            if k in marks["repeats"] or k not in self.t.duplicates:
                m.add_command(label="Not a repeated frame" if k in marks["repeats"] else "Repeated frame: replace with a new one",
                              command=lambda: self.toggle("repeats", k))
        for box in marks["rebuild"]:
            if box[0] <= k <= box[1]:
                m.add_command(label=f"Remove the box {box[0]}–{box[1]}", command=lambda b=box: self.remove_box(b))
        m.add_command(label="Clear all marks", command=self.clear)
        m.tk_popup(e.x_root, e.y_root)
