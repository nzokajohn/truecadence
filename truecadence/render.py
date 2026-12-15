"""Fix timing, convert frame rate, optionally AI-upscale. Same plan and maths as the macOS app, on PyTorch
(NVIDIA CUDA, Apple GPU via MPS, or CPU)."""
import contextlib
import math
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from . import models
from .analyze import analyze
from .media import ClipInfo, Writer, float_frames, probe, suggested_output, to_planes
from .timing import compute_timing, make_plan, op_source, uneven_frames

RISKY = 0.01  # share of unsure pixels above which a new frame is listed for a look; clean motion stays below ~0.007

RGB = [2, 0, 1]  # ffmpeg gbrp planes -> R, G, B
GBR = [1, 2, 0]  # R, G, B -> G, B, R


def device():
    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


@dataclass
class Settings:
    out_fps: float | None = None   # None = keep the source rate (timing fix only)
    slow: int = 1                  # 1 normal, 2 half speed, 4 quarter speed
    upscale: int = 1               # 1 off, 2 or 4
    upscaler: str = "span"         # span | nomos
    codec: str = "hevc"            # h264 | hevc | prores
    folder: Path | None = None     # None = next to the original, with a _truecadence suffix
    sensitivity: float = 1.0
    output: Path | None = None     # exact output file (overrides folder / automatic name)
    rebuild: tuple = ()            # (in, out) source frames: keep both, make every frame between them new
    keep: tuple = ()               # source frames to leave exactly as they are
    section: tuple | None = None   # (first, last) source frame: render only this piece (a test)
    real_frames: tuple = ()        # source positions where the nearest real frame is used instead of a new one
    safe_risky: bool = False       # do that at every new frame that may ghost

    def ratio(self, info):
        return (self.out_fps / info.fps if self.out_fps else 1.0) * max(1, self.slow)

    def needed_models(self):
        keys = list(models.NEEDED["interpolate"])
        if self.upscale > 1:
            keys += ["nomos4"] if self.upscaler == "nomos" else [f"span{self.upscale}"]
        return keys


class Interpolator:
    """RIFE v4.26 finds motion + blend mask at <= 960x540; the in-between is warped from the full-size frames."""
    AREA = 960 * 540

    def __init__(self, dev):
        from .rife import load
        self.dev = dev
        self.net = load(str(models.path("rife"))).to(dev)
        self.cache = None

    @torch.no_grad()
    def __call__(self, a, b, phase):  # a, b: (3, H, W) RGB 0-1 on device
        _, h, w = a.shape
        s = min(1.0, math.sqrt(self.AREA / (w * h)))
        fw, fh = max(8, round(w * s)), max(8, round(h * s))
        pw, ph = (fw + 63) // 64 * 64, (fh + 63) // 64 * 64
        if self.cache is None or self.cache[0] != (pw, ph):
            ys, xs = torch.meshgrid(torch.linspace(-1, 1, ph), torch.linspace(-1, 1, pw), indexing="ij")
            grid = torch.stack((xs, ys))[None].to(self.dev)
            scale = torch.tensor([2 / (pw - 1), 2 / (ph - 1)], device=self.dev).view(1, 2, 1, 1)
            self.cache = ((pw, ph), grid, scale)
        _, grid, scale = self.cache

        def small(x):
            x = x[None] if (fw, fh) == (w, h) else F.interpolate(x[None], (fh, fw), mode="bilinear", antialias=True,
                                                                     align_corners=False)
            return F.pad(x, (0, pw - fw, 0, ph - fh), mode="replicate")
        ts = torch.full((1, 1, ph, pw), float(phase), device=self.dev)
        flow, mask = self.net(small(a), small(b), ts, grid, scale)
        flow, mask = flow[:, :, :fh, :fw], mask[:, :, :fh, :fw]
        if (fw, fh) != (w, h):
            flow = F.interpolate(flow, (h, w), mode="bilinear", align_corners=False)
            mask = F.interpolate(mask, (h, w), mode="bilinear", align_corners=False)
        flow = flow * torch.tensor([w / fw, h / fh] * 2, device=self.dev).view(1, 4, 1, 1)  # -> full-size pixels
        ys, xs = torch.meshgrid(torch.arange(h, device=self.dev, dtype=torch.float32),
                                torch.arange(w, device=self.dev, dtype=torch.float32), indexing="ij")

        def warp(img, fx, fy):  # border clamp = RIFE's replicate padding
            g = torch.stack(((xs + fx) * 2 / (w - 1) - 1, (ys + fy) * 2 / (h - 1) - 1), -1)[None].clamp(-1, 1)
            return F.grid_sample(img[None], g, mode="bilinear", padding_mode="zeros", align_corners=True)[0]
        m = mask[0]
        wa, wb = warp(a, flow[0, 0], flow[0, 1]), warp(b, flow[0, 2], flow[0, 3])
        # Risk of ghosting: share of pixels taken from both frames where the two moved pictures disagree.
        unsure = (m[0] > 0.15) & (m[0] < 0.85) & ((wa[1] - wb[1]).abs() > 0.1)
        self.risk = float(unsure[2::4, 2::4].float().mean())
        return m * wa + (1 - m) * wb


class Upscaler:
    """SPAN (2x/4x) or Nomos2 (4x; 2x = 4x then halved), 256 px tiles with 16 px overlap, then the colour fix."""
    TILE, OVERLAP = 256, 16

    def __init__(self, dev, factor, kind):
        from .sr_archs import load_nomos2, load_span
        self.dev, self.factor = dev, factor
        self.halve = kind == "nomos" and factor == 2
        self.k = 4 if kind == "nomos" else factor
        net = load_nomos2(str(models.path("nomos4"))) if kind == "nomos" else load_span(str(models.path(f"span{factor}")), factor)
        self.net = net.to(dev)

    def spans(self, size):
        T, O = self.TILE, self.OVERLAP
        if size <= T:
            return [(0, 0, size)]
        origins = sorted(set(list(range(0, size - T, T - O)) + [size - T]))
        out, frm = [], 0
        for i, o in enumerate(origins):
            to = size if i == len(origins) - 1 else o + T - O // 2
            out.append((o, frm, to))
            frm = to
        return out

    @torch.no_grad()
    def __call__(self, f):  # (3, h, w) RGB 0-1
        _, h, w = f.shape
        k, T = self.k, self.TILE
        big = torch.empty((3, h * k, w * k), device=self.dev)
        fp = F.pad(f[None], (0, max(0, T - w), 0, max(0, T - h)), mode="replicate")[0]  # small frames: edge-extend
        for oy, y0, y1 in self.spans(h):
            for ox, x0, x1 in self.spans(w):
                r = self.net(fp[:, oy:oy + T, ox:ox + T][None])[0]
                big[:, y0 * k:y1 * k, x0 * k:x1 * k] = r[:, (y0 - oy) * k:(y1 - oy) * k, (x0 - ox) * k:(x1 - ox) * k]
        big = color_fix(big, f, k)
        return F.avg_pool2d(big[None], 2)[0] if self.halve else big


def color_fix(big, src, k, r=3):
    """Shrink the result to source size, take the smoothed difference to the source, add it back at full size:
    colour matches the source, model detail stays."""
    d = src - F.avg_pool2d(big[None], k)[0]
    d = F.avg_pool2d(F.pad(d[None], (r, r, r, r), mode="replicate"), 2 * r + 1, stride=1)[0]
    return big + F.interpolate(d[None], scale_factor=k, mode="bilinear", align_corners=False)[0]


@dataclass
class Result:
    output: Path
    frames: int
    interpolated: int
    seconds: float
    risky: list = field(default_factory=list)  # (output frame, source position, score, small PPM picture)
    uneven_before: int = 0
    uneven_after: int | None = None            # None = not measured


@contextlib.contextmanager
def keep_awake():
    """The computer doesn't go to sleep while this runs (the screen may)."""
    p = None
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    else:
        cmd = (["caffeinate", "-i", "-w", str(os.getpid())] if sys.platform == "darwin" else
               ["systemd-inhibit", "--what=sleep:idle", "--who=TrueCadence", "--why=Rendering", "sleep", "infinity"])
        if shutil.which(cmd[0]):
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        if p:
            p.terminate()
            p.wait()
        elif sys.platform == "win32":
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)


def process(path, s: Settings, progress=lambda stage, p: None, log=print, cancel=lambda: False, markers=None) -> Result:
    with keep_awake():
        return _process(path, s, progress, log, cancel, markers)


def _process(path, s, progress, log, cancel, markers) -> Result:
    """Analyse, plan and render one clip. progress(stage, 0..1) with stage 'analyse' or 'render'.
    markers: path for a JSON list of review markers (output frame numbers), as the macOS app writes them."""
    models.download_all(s.needed_models(), log)
    info = probe(path)
    log(f"{info.path.name}: {info.width}x{info.height} · {info.fps:.3f} fps · {info.color_label}")
    t0 = time.time()
    a = analyze(info, lambda p: progress("analyse", p), cancel)
    timing = compute_timing(a, s.sensitivity, s.rebuild, s.keep)
    log(f"  {a.count} frames · {len(timing.cuts)} cuts · {len(timing.duplicates)} repeats · "
        f"{len(timing.retimed)} retimed · {len(timing.glitches)} glitches")
    ops = make_plan(timing, s.ratio(info))
    first = 0
    if s.section:
        lo = min(max(0, s.section[0]), a.count - 2)
        s = replace(s, section=(lo, min(a.count - 1, max(lo + 1, s.section[1]))))
        inside = [j for j, op in enumerate(ops) if s.section[0] - 1e-6 <= op_source(op) <= s.section[1] + 1e-6]
        first, ops = inside[0], ops[inside[0]:inside[-1] + 1]
    out, risky = render(info, ops, s, lambda p: progress("render", p), cancel, first)
    if markers:
        write_markers(markers, timing, s.ratio(info), len(ops), risky)
    mixes = sum(op[0] == "mix" for op in ops)
    log(f"  -> {out} ({len(ops)} frames, {mixes} new) in {time.time() - t0:.0f} s")
    if risky:
        log(f"  {len(risky)} new frames may ghost (source frames {', '.join(f'{r[1]:.1f}' for r in risky[:12])}"
            f"{' …' if len(risky) > 12 else ''})" + (": real frames used there" if s.safe_risky else ""))
    # The finished file, measured like the source: at its frame step, so the motion per step is the same size.
    before, after = uneven_frames(timing, s.section), None
    try:
        after = uneven_frames(compute_timing(analyze(probe(out), cancel=cancel, every=max(1, round(s.ratio(info)))), s.sensitivity))
        log(f"  smoothness check: uneven frames {before} before, {after} after")
    except Exception as e:  # the render itself is done: only the count is missing
        log(f"  smoothness check not done: {e}")
    return Result(out, len(ops), mixes, time.time() - t0, risky, before, after)


def thumb(img, width=360):
    """Small PPM picture (tk shows it as is)."""
    k = max(1, img.shape[2] // width)
    p = (F.avg_pool2d(img[None], k)[0].clamp(0, 1) * 255).byte().permute(1, 2, 0).cpu().numpy()
    return b"P6 %d %d 255\n" % (p.shape[1], p.shape[0]) + p.tobytes()


def render(info: ClipInfo, ops, s: Settings, progress, cancel, first=0):
    """Writes the file. first: output frames of the whole plan before ops[0] (a section's sound starts there).
    Returns (path, new frames that may ghost)."""
    dev = device()
    interp = Interpolator(dev) if any(op[0] == "mix" for op in ops) else None
    up = Upscaler(dev, s.upscale, s.upscaler) if s.upscale > 1 else None
    ow, oh = info.width * s.upscale, info.height * s.upscale
    enc_fps = s.out_fps or info.fps
    tempo = enc_fps / (info.fps * s.ratio(info))
    out = Path(s.output) if s.output else suggested_output(info, s.codec, s.folder, "_test" if s.section else "")
    w = Writer(info, out, ow, oh, enc_fps, len(ops), s.codec, tempo, first / enc_fps * tempo)
    start = min(op[1] for op in ops)
    dec = float_frames(info, start)
    frames, next_src, ok, risky = {}, start, False, []

    def frame(i):
        nonlocal next_src
        while next_src <= i:
            b = dec.read()
            if b is None:  # stream shorter than the analysis saw: hold the last frame
                return frames[max(frames)]
            frames[next_src] = torch.from_numpy(to_planes(b, info.width, info.height)[RGB].copy()).to(dev)
            next_src += 1
        return frames[i]
    try:
        for j, op in enumerate(ops):
            if cancel():
                raise RuntimeError("Cancelled")
            if op[0] == "copy":
                img = frame(op[1])
            else:
                a, b = frame(op[1]), frame(op[2])
                img, at = interp(a, b, op[3]), op_source(op)
                chosen = any(abs(x - at) < 0.49 / s.ratio(info) for x in s.real_frames)
                if interp.risk > RISKY or chosen:
                    risky.append((j, at, interp.risk, thumb(img)))
                    if s.safe_risky or chosen:
                        img = a if op[3] < 0.5 else b
            if up:
                img = up(img)
            w.write(img[GBR].float().cpu().numpy())
            low = op[1]
            for k in [k for k in frames if k < low - 8]:  # ponytail: keeps 8 frames back; ops only walk forward
                del frames[k]
            if j % 4 == 0:
                progress(j / len(ops))
        w.finish()
        ok = True
    finally:
        dec.close()
        if not ok:
            w.kill()
            out.unlink(missing_ok=True)
    progress(1.0)
    return out, risky


def write_markers(path, timing, ratio, frames, risky=()):
    """{"markers": [{"frame", "duration", "kind", "note"}]}: green 'repaired' runs, blue 'cut', cyan 'seam', red 'risky'."""
    import json

    def at(src):
        return min(frames - 1, max(0, round(timing.times[src] * ratio)))
    marks = []
    fixed = sorted(set(timing.duplicates) | set(timing.glitches))
    i = 0
    while i < len(fixed):  # neighbouring repairs become one marker
        j = i
        while j + 1 < len(fixed) and fixed[j + 1] - fixed[j] <= 2:
            j += 1
        a, b = at(fixed[i]), at(fixed[j])
        n = j - i + 1
        marks.append({"frame": a, "duration": max(1, b - a + 1), "kind": "repaired",
                      "note": f"{n} repeated or broken frame{'s' if n > 1 else ''} replaced with new in-betweens"})
        i = j + 1
    marks += [{"frame": at(c), "duration": 1, "kind": "cut", "note": "Cut: frames are never blended across it"}
              for c in timing.cuts]
    marks += [{"frame": at(c), "duration": 1, "kind": "seam",
               "note": "Extension seam: the picture jumps ahead here; spread over about 1 s"} for c in timing.seams]
    marks += [{"frame": r[0], "duration": 1, "kind": "risky", "note": f"Check: in-between may ghost (score {r[2]:.3f})"}
              for r in risky]
    Path(path).write_text(json.dumps({"markers": sorted(marks, key=lambda m: m["frame"])}))
