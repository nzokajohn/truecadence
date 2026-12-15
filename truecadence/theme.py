"""Dark look for the window: rounded controls drawn here at the screen's own scale, so nothing is blurry."""
import struct
import sys
import tkinter as tk
import zlib
from tkinter import ttk

import numpy as np

BG, PANEL, FIELD, LINE, INK, DIM = "#0e1318", "#151c23", "#202a33", "#33414e", "#e8edf2", "#93a1af"
JADE, JADE_LIGHT, JADE_DARK = "#22b68a", "#3fcfa3", "#188566"


def sharp():
    """Call before the window exists: Windows then doesn't stretch it as a blurry picture on high-DPI screens."""
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


def dark_title(window):
    if sys.platform == "win32":
        import ctypes
        window.update_idletasks()
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.windll.user32.GetParent(window.winfo_id()), 20, ctypes.byref(on), 4)


def rgb(colour):
    return np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)], float)


def png(a):
    """Image bytes from an (h, w, 4) array."""
    h, w = a.shape[:2]
    rows = b"".join(b"\0" + r.tobytes() for r in a.clip(0, 255).round().astype(np.uint8))
    chunk = lambda kind, d: struct.pack(">I", len(d)) + kind + d + struct.pack(">I", zlib.crc32(kind + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def strokes(size, lines, width, colour):
    """Round-ended lines on a clear square (check mark, arrow). Points as parts of the size."""
    y, x = np.mgrid[0:size, 0:size] + 0.5
    d = np.full((size, size), 1e9)
    for (x0, y0), (x1, y1) in lines:
        x0, y0, x1, y1 = (v * size for v in (x0, y0, x1, y1))
        t = np.clip(((x - x0) * (x1 - x0) + (y - y0) * (y1 - y0)) / ((x1 - x0) ** 2 + (y1 - y0) ** 2), 0, 1)
        d = np.minimum(d, np.hypot(x - x0 - t * (x1 - x0), y - y0 - t * (y1 - y0)))
    a = np.empty((size, size, 4))
    a[..., :3], a[..., 3] = rgb(colour), np.clip(width / 2 + 0.5 - d, 0, 1) * 255
    return a


def box(size, r, fill, border):
    """Rounded square with a thin border."""
    p = np.abs(np.mgrid[0:size, 0:size] + 0.5 - size / 2) - (size / 2 - r)
    d = np.hypot(*np.maximum(p, 0)) + np.minimum(p.max(0), 0) - r
    inside = np.clip(-0.5 - d, 0, 1)[..., None]
    a = np.empty((size, size, 4))
    a[..., :3], a[..., 3] = rgb(fill) * inside + rgb(border) * (1 - inside), np.clip(0.5 - d, 0, 1) * 255
    return a


def over(top, below):
    k = top[..., 3:] / 255
    out = below.copy()
    out[..., :3] = top[..., :3] * k + below[..., :3] * (1 - k)
    return out


def apply(root):
    """Sets the look; returns the scale: pixels per pixel of a normal screen."""
    k = max(1.0, root.winfo_fpixels("1i") / (72 if root.tk.call("tk", "windowingsystem") == "aqua" else 96))
    root.config(bg=BG)
    s = ttk.Style(root)
    s.theme_use("clam")
    family = {"win32": "Segoe UI", "darwin": "Helvetica Neue"}.get(sys.platform, "DejaVu Sans")
    size = 12 if sys.platform == "darwin" else 9
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tk.font.nametofont(name, root=root).configure(family=family, size=size)
    root.fonts = {"title": (family, size + 4, "bold"), "number": (family, size + 5, "bold"), "bold": (family, size, "bold"),
                  "small": (family, size - 1)}
    root.images = images = []

    def image(a):
        images.append(tk.PhotoImage(master=root, data=png(a)))
        return images[-1]
    n, r = round(24 * k), 5 * k

    def element(name, normal, *states):
        s.element_create(name, "image", image(box(n, r, *normal)), *[(*st, image(box(n, r, *c))) for st, c in states],
                         border=round(r + 2), sticky="nsew")
    element("Dark.button", (FIELD, LINE), (("disabled",), (PANEL, FIELD)), (("pressed",), (LINE, LINE)), (("active",), ("#2a3641", LINE)))
    element("Jade.button", (JADE_DARK, JADE), (("disabled",), (PANEL, FIELD)), (("pressed",), (JADE_DARK, JADE_DARK)), (("active",), (JADE, JADE_LIGHT)))
    element("Dark.field", (FIELD, LINE), (("focus",), (FIELD, JADE)), (("active",), ("#2a3641", LINE)))
    arrow = round(12 * k)
    s.element_create("Dark.arrow", "image", image(strokes(arrow, [((.2, .35), (.5, .68)), ((.5, .68), (.8, .35))], 1.5 * k, DIM)), sticky="")
    c = round(17 * k)
    tick = strokes(c, [((.26, .52), (.43, .69)), ((.43, .69), (.75, .33))], 1.9 * k, "#ffffff")
    s.element_create("Dark.check", "image", image(box(c, 4 * k, FIELD, "#4a5a68")),
                     ("selected", image(over(tick, box(c, 4 * k, JADE, JADE)))), ("active", image(box(c, 4 * k, "#2a3641", JADE))), sticky="")

    pad = round(4 * k)
    s.configure(".", background=BG, foreground=INK, fieldbackground=FIELD, bordercolor=LINE, darkcolor=BG, lightcolor=BG,
                troughcolor=PANEL, insertcolor=INK, selectbackground=JADE_DARK, selectforeground="#ffffff", font="TkDefaultFont")
    s.map(".", foreground=[("disabled", "#5b6875")])
    for style, name in (("TButton", "Dark.button"), ("Jade.TButton", "Jade.button")):
        s.layout(style, [(name, {"sticky": "nsew", "children": [("Button.padding", {"sticky": "nsew", "children": [
            ("Button.label", {"sticky": "nsew"})]})]})])
        s.configure(style, padding=(round(10 * k), pad), anchor="center", width=0)
    for style in ("TButton", "Jade.TButton", "TCombobox", "TEntry"):  # what shows behind the rounded corners
        s.configure(style, background=PANEL)
        s.map(style, background=[("", PANEL)])
    s.configure("Jade.TButton", font=root.fonts["bold"], foreground="#ffffff", padding=(round(12 * k), round(7 * k)))
    s.layout("TCombobox", [("Dark.field", {"sticky": "nsew", "children": [
        ("Dark.arrow", {"side": "right", "sticky": ""}),
        ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]})])
    s.configure("TCombobox", padding=(round(8 * k), pad))
    s.map("TCombobox", selectbackground=[("", FIELD)], selectforeground=[("", INK)])
    s.layout("TEntry", [("Dark.field", {"sticky": "nsew", "children": [("Entry.padding", {"sticky": "nsew", "children": [
        ("Entry.textarea", {"sticky": "nsew"})]})]})])
    s.configure("TEntry", padding=(round(8 * k), pad))
    s.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nsew", "children": [
        ("Dark.check", {"side": "left", "sticky": ""}), ("Checkbutton.label", {"side": "left", "sticky": ""})]})])
    s.configure("TCheckbutton", padding=(0, round(2 * k)))
    s.configure("TProgressbar", background=JADE, lightcolor=JADE, darkcolor=JADE, bordercolor=PANEL, thickness=round(5 * k))
    for way in ("Vertical", "Horizontal"):  # a plain bar without arrow buttons
        s.layout(f"{way}.TScrollbar", [(f"{way}.Scrollbar.trough", {"sticky": "nsew", "children": [
            (f"{way}.Scrollbar.thumb", {"expand": "1", "sticky": "nsew"})]})])
    s.configure("TScrollbar", background=LINE, troughcolor=PANEL, bordercolor=PANEL, lightcolor=LINE, darkcolor=LINE,
                gripcount=0, width=round(10 * k), arrowsize=round(10 * k))
    s.map("TScrollbar", background=[("disabled", PANEL), ("active", DIM)], lightcolor=[("disabled", PANEL)], darkcolor=[("disabled", PANEL)])
    s.configure("Treeview", background=PANEL, fieldbackground=PANEL, borderwidth=0, relief="flat", rowheight=round(26 * k))
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nsew"})])
    s.map("Treeview", background=[("selected", "#1d4a40")], foreground=[("selected", "#ffffff")])
    s.configure("Treeview.Heading", background=PANEL, foreground=DIM, relief="flat", borderwidth=0, padding=(pad, pad))
    s.map("Treeview.Heading", background=[("active", PANEL)])
    # Panels (the settings column): the same controls on a lighter ground
    s.configure("Panel.TFrame", background=PANEL)
    for style in ("Panel.TLabel", "Head.TLabel", "Dim.TLabel", "Panel.TCheckbutton"):
        s.configure(style, background=PANEL)
    s.map("Panel.TCheckbutton", background=[("active", PANEL)])
    s.map("TCheckbutton", background=[("active", BG)])
    s.configure("Head.TLabel", font=root.fonts["bold"])
    s.configure("Dim.TLabel", foreground=DIM, font=root.fonts["small"])
    s.configure("Status.TLabel", foreground=DIM, font=root.fonts["small"])
    for option, value in (("background", FIELD), ("foreground", INK), ("selectBackground", JADE_DARK), ("selectForeground", "#ffffff"),
                          ("borderWidth", 0), ("highlightThickness", 0)):
        root.option_add(f"*TCombobox*Listbox.{option}", value)
    for option, value in (("background", FIELD), ("foreground", INK), ("activeBackground", JADE_DARK), ("activeForeground", "#ffffff"), ("borderWidth", 0)):
        root.option_add(f"*Menu.{option}", value)
    for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):  # the wheel scrolls; it must not change a setting on the way
        root.unbind_class("TCombobox", event)
    return k
