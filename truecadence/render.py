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

from . import effects, models
from .analyze import analyze
from .layers import Layers
from .media import SEQUENCES, ClipInfo, Writer, float_frames, probe, suggested_output, to_planes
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
    codec: str = "hevc"            # a key of media.CODECS
    folder: Path | None = None     # None = next to the original, with a _truecadence suffix
    sensitivity: float = 1.0
    output: Path | None = None     # exact output file (overrides folder / automatic name)
    rebuild: tuple = ()            # (in, out) source frames: keep both, make every frame between them new
    keep: tuple = ()               # source frames to leave exactly as they are
    section: tuple | None = None   # (first, last) source frame: render only this piece (a test)
    real_frames: tuple = ()        # source positions where the nearest real frame is used instead of a new one
    safe_risky: bool = False       # do that at every new frame that may ghost
    # Advanced, all off by default (effects.py)
    shutter: float = 0             # motion blur: shutter angle in degrees
    deflicker: int = 0             # calm boiling textures: 1 light, 2 strong
    color_match: bool = False      # smooth sudden colour or exposure steps (extension joins always are)
    steady: bool = False           # smooth small camera wobble, crops in 2%
    grain: int = 0                 # film grain: 1 light, 2 medium, 3 heavy
    gauge: int = 35                # its size: 16, 35 or 65 (mm)
    trim_still: bool = False       # cut the frames that stand still at the start and end, keeping one
    deband: bool = False           # smooth the steps in soft gradients (8-bit sources)
    look: Path | None = None       # match colour and exposure to this clip
    loop: bool = False             # the end flows back into the start; the clip gets up to 0.5 s shorter
    conform: bool = False          # reach a rate close to the source's by playing faster or slower, without new frames
    # More marks by hand, in source frames
    cuts: tuple = ()               # a new shot starts here
    no_cuts: tuple = ()            # a found cut that isn't one
    repeats: tuple = ()            # repeated frame: replace with a new one
    layers: bool = False           # separate moving subjects (experimental, see layers.py)

    def ratio(self, info):
        change = self.out_fps / info.fps if self.out_fps else 1.0
        return (1.0 if self.conform and 1.0001 < change <= 1.05 else change) * max(1, self.slow)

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
        self.cache = {}

    @torch.no_grad()
    def motion(self, a, b, phase, area=AREA):  # a, b: (3, H, W) RGB 0-1 on device
        """(flow, mask) at full size: pixels to a (0, 1) and to b (2, 3); share taken from a."""
        _, h, w = a.shape
        s = min(1.0, math.sqrt(area / (w * h)))
        fw, fh = max(8, round(w * s)), max(8, round(h * s))
        pw, ph = (fw + 63) // 64 * 64, (fh + 63) // 64 * 64
        if (pw, ph) not in self.cache:
            ys, xs = torch.meshgrid(torch.linspace(-1, 1, ph), torch.linspace(-1, 1, pw), indexing="ij")
            self.cache[pw, ph] = (torch.stack((xs, ys))[None].to(self.dev),
                                  torch.tensor([2 / (pw - 1), 2 / (ph - 1)], device=self.dev).view(1, 2, 1, 1))
        grid, scale = self.cache[pw, ph]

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
        return flow[0] * torch.tensor([w / fw, h / fh] * 2, device=self.dev).view(4, 1, 1), mask[0]

    @torch.no_grad()
    def blend(self, a, b, motion):
        flow, m = motion
        ys, xs = effects.grid(*a.shape[1:], self.dev)
        wa, wb = effects.sample(a, xs + flow[0], ys + flow[1]), effects.sample(b, xs + flow[2], ys + flow[3])
        # Risk of ghosting: share of pixels taken from both frames where the two moved pictures disagree.
        unsure = (m[0] > 0.15) & (m[0] < 0.85) & ((wa[1] - wb[1]).abs() > 0.1)
        self.risk = float(unsure[2::4, 2::4].float().mean())
        return m * wa + (1 - m) * wb

    def __call__(self, a, b, phase):
        return self.blend(a, b, self.motion(a, b, phase))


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
    analysis: object = None                    # for another render of the same clip
    start: float = 0.0                         # seconds into the original where the result starts
    speed: float = 1.0                         # seconds of the original per second of the result
    fps: float = 24.0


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


def process(path, s: Settings, progress=lambda stage, p: None, log=print, cancel=lambda: False, markers=None, analysis=None) -> Result:
    """analysis: from an earlier run on the same file, so it isn't done again."""
    with keep_awake():
        return _process(path, s, progress, log, cancel, markers, analysis)


def _process(path, s, progress, log, cancel, markers, analysis=None) -> Result:
    """Analyse, plan and render one clip. progress(stage, 0..1) with stage 'analyse' or 'render'.
    markers: path for a JSON list of review markers (output frame numbers), as the macOS app writes them."""
    models.download_all(s.needed_models(), log)
    info = analysis.info if analysis else probe(path)
    log(f"{info.path.name}: {info.width}x{info.height} · {info.fps:.3f} fps · {info.color_label}")
    t0 = time.time()
    a = analysis or analyze(info, lambda p: progress("analyse", p), cancel)
    timing = compute_timing(a, s.sensitivity, s.rebuild, s.keep, s.cuts, s.no_cuts, s.repeats)
    hand = {k for lo, hi in s.rebuild for k in range(lo + 1, hi)}
    log(f"  {a.count} frames · {len(timing.cuts)} cuts · {len(set(timing.duplicates) - hand)} repeats · "
        f"{len(timing.retimed)} retimed · {len(timing.glitches)} glitches" + (f" · {len(hand)} rebuilt by hand" if hand else ""))
    ops = make_plan(timing, s.ratio(info))
    first = 0
    if s.section:
        lo = min(max(0, s.section[0]), a.count - 2)
        s = replace(s, section=(lo, min(a.count - 1, max(lo + 1, s.section[1]))))
        inside = [j for j, op in enumerate(ops) if s.section[0] - 1e-6 <= op_source(op) <= s.section[1] + 1e-6]
        first, ops = inside[0], ops[inside[0]:inside[-1] + 1]
    elif s.trim_still and timing.still_head + timing.still_tail:
        inside = [j for j, op in enumerate(ops)
                  if timing.still_head - 1e-6 <= op_source(op) <= a.count - 1 - timing.still_tail + 1e-6]
        log(f"  still frames trimmed: {inside[0]} at the start, {len(ops) - 1 - inside[-1]} at the end")
        first, ops = inside[0], ops[inside[0]:inside[-1] + 1]
    # Loop: the first frames are blended into the last ones, then dropped, so the end runs into the start.
    head = min(12, max(1, round((s.out_fps or info.fps) / 2)), len(ops) // 4) if s.loop and not s.section else 0
    out, risky = render(info, a, timing, ops, s, lambda p: progress("render", p), cancel, first, head, log)
    ops = ops[head:]
    if markers:
        write_markers(markers, timing, s.ratio(info), len(ops), risky, first + head)
    mixes = sum(op[0] == "mix" for op in ops)
    log(f"  -> {out} ({len(ops)} frames, {mixes} new) in {time.time() - t0:.0f} s")
    if risky:
        log(f"  {len(risky)} new frames may ghost (source frames {', '.join(f'{r[1]:.1f}' for r in risky[:12])}"
            f"{' …' if len(risky) > 12 else ''})" + (": real frames used there" if s.safe_risky else ""))
    # The finished file, measured like the source: at its frame step, so the motion per step is the same size.
    before, after, enc_fps = uneven_frames(timing, s.section), None, s.out_fps or info.fps
    try:
        after = uneven_frames(compute_timing(analyze(probe(out, enc_fps), cancel=cancel, every=max(1, round(s.ratio(info)))), s.sensitivity))
        log(f"  smoothness check: uneven frames {before} before, {after} after")
    except Exception as e:  # the render itself is done: only the count is missing
        log(f"  smoothness check not done: {e}")
    return Result(out, len(ops), mixes, time.time() - t0, risky, before, after, a,
                  (first + head) / (s.ratio(info) * info.fps), enc_fps / (info.fps * s.ratio(info)), enc_fps)


def thumb(img, width=360):
    """Small PPM picture (tk shows it as is)."""
    k = max(1, img.shape[2] // width)
    p = (F.avg_pool2d(img[None], k)[0].clamp(0, 1) * 255).byte().permute(1, 2, 0).cpu().numpy()
    return b"P6 %d %d 255\n" % (p.shape[1], p.shape[0]) + p.tobytes()


@torch.no_grad()
def render(info: ClipInfo, a, timing, ops, s: Settings, progress, cancel, first=0, head=0, log=print):
    """Writes the file. first: output frames of the whole plan before ops[0] (the sound starts there); head: frames at
    the start that only feed the loop's end. Returns (path, new frames that may ghost)."""
    dev = device()
    W, H, ratio, times, cuts = info.width, info.height, s.ratio(info), timing.times, set(timing.cuts)
    broken = set(timing.glitches)
    moving = any(op[0] == "mix" for op in ops) or s.shutter or s.deflicker or head
    interp = Interpolator(dev) if moving else None
    apart = Layers(interp) if s.layers and moving else None
    up = Upscaler(dev, s.upscale, s.upscaler) if s.upscale > 1 else None
    enc_fps = s.out_fps or info.fps
    tempo = enc_fps / (info.fps * ratio)

    gains = look = None
    if s.color_match or timing.seams:  # a generation join usually jumps in colour too
        means, shape = effects.plane_means(info)
        found = effects.color_jump_gains(means, timing.cuts, info.fps, shape, None if s.color_match else timing.seams)
        if found:
            gains = torch.from_numpy(found[0]).to(dev)
            log(f"  {len(found[1])} colour jump{'s' if len(found[1]) > 1 else ''} smoothed")
    if s.look and Path(s.look).resolve() != info.path.resolve():  # the reference itself is left as it is
        look = effects.look_transfer(effects.look_stats(info), effects.look_stats(probe(s.look)))
    steady = effects.steady_corrections(a, timing.cuts, info.fps, W) if s.steady else None

    out = Path(s.output) if s.output else suggested_output(info, s.codec, s.folder, "_test" if s.section else "")
    w = Writer(info, out, W * s.upscale, H * s.upscale, enc_fps, len(ops) - head, s.codec, tempo,
               (first + head) / enc_fps * tempo)
    start = max(0, min(op[1] for op in ops) - (6 if apart else 2))  # spare frames for calming, motion blur and layers
    dec = float_frames(info, start)
    frames, clean, next_src, ok, risky, heads = {}, {}, start, False, [], []

    def raw(i):
        nonlocal next_src
        while next_src <= i:
            b = dec.read()
            if b is None:  # stream shorter than the analysis saw: hold the last frame
                return frames[max(frames)]
            f = torch.from_numpy(to_planes(b, W, H)[RGB].copy()).to(dev)
            if gains is not None and next_src < len(gains):
                f = f * gains[next_src].view(3, 1, 1)
            if s.deband and info.bit_depth <= 8:
                f = effects.deband(f)
            frames[next_src] = look(f) if look else f
            next_src += 1
        return frames[i]

    def between(i, gap):  # frame i has a neighbour on both sides in its own shot, far enough apart to show motion
        return 0 < i < a.count - 1 and i not in cuts and i + 1 not in cuts and times[i + 1] - times[i - 1] >= gap

    def frame(i):
        if not s.deflicker or not between(i, 0.5):
            return raw(i)
        if i not in clean:
            p, f, n = raw(i - 1), raw(i), raw(i + 1)
            m = interp.motion(p, n, (times[i] - times[i - 1]) / (times[i + 1] - times[i - 1]), Interpolator.AREA / 4)
            clean[i] = effects.deflicker(f, interp.blend(p, n, m), s.deflicker)
        return clean[i]

    def around(x, y):
        """Up to two more frames on each side of x and y, in the same shot, each showing new motion."""
        left, right = [x], [y]
        for i in range(x - 1, max(start, x - 6) - 1, -1):
            if i + 1 in cuts or len(left) == 3:
                break
            if i not in broken and times[left[0]] - times[i] >= 0.5:
                left.insert(0, i)
        for i in range(y + 1, min(a.count - 1, y + 6) + 1):
            if i in cuts or len(right) == 3:
                break
            if i not in broken and times[i] - times[right[-1]] >= 0.5:
                right.append(i)
        return left + right, len(left) - 1

    def real_motion(i):
        """Motion at a real frame and the time it spans, from its neighbours (one side at shot ends), or None."""
        if between(i, 1):
            x, y = i - 1, i + 1
        elif i + 1 < a.count and i + 1 not in cuts and times[i + 1] - times[i] >= 0.5:
            x, y = i, i + 1
        elif i > 0 and i not in cuts and times[i] - times[i - 1] >= 0.5:
            x, y = i - 1, i
        else:
            return None
        gap = times[y] - times[x]
        return interp.motion(frame(x), frame(y), (times[i] - times[x]) / gap, Interpolator.AREA / 4), gap
    try:
        for j, op in enumerate(ops):
            if cancel():
                raise RuntimeError("Cancelled")
            at, flow = op_source(op), None
            if op[0] == "copy":
                img, real = frame(op[1]), op[1]
            else:
                x, y = frame(op[1]), frame(op[2])
                m, real = interp.motion(x, y, op[3]), None
                img, flow = interp.blend(x, y, m), (m, max(0.25, times[op[2]] - times[op[1]]))
                risk = interp.risk
                if apart:
                    near, i = around(op[1], op[2])
                    gap = times[op[2]] - times[op[1]]
                    img = apart(img, [frame(n) for n in near], [(times[n] - times[op[1]]) / gap for n in near], i, near, op[3])
                chosen = any(abs(p - at) < 0.49 / ratio for p in s.real_frames)
                if (risk > RISKY or chosen) and j >= head:
                    risky.append((j - head, at, risk, thumb(img)))
                    if s.safe_risky or chosen:
                        img, real = (x, op[1]) if op[3] < 0.5 else (y, op[2])
            if s.shutter:
                flow = flow if real is None else real_motion(real)
                if flow:
                    (f, _), gap = flow
                    img = effects.motion_blur(img, (f[2:] - f[:2]) * (s.shutter / 360 / (ratio * gap)))
            if steady is not None:
                i, q = int(at), at - int(at)
                dx, dy = steady[i] * (1 - q) + steady[min(i + 1, a.count - 1)] * q
                img = effects.shift_frame(img, float(dx), float(dy))
            if j < head:
                heads.append(img)
                continue
            k = j - (len(ops) - head)
            if k >= 0 and head:
                img = interp(img, heads[k], (k + 1) / (head + 1))
            if up:
                img = up(img)
            if s.grain:
                img = effects.add_grain(img, s.grain, j, s.gauge)
            w.write(img[GBR].float().cpu().numpy())
            for store in (frames, clean):  # ponytail: keeps 8 frames back; ops only walk forward
                for k in [k for k in store if k < op[1] - 8]:
                    del store[k]
            if j % 4 == 0:
                progress(j / len(ops))
        w.finish()
        ok = True
        if apart:
            log(f"  moving subjects separated in {apart.used} new frames")
    finally:
        dec.close()
        if not ok:
            w.kill()
            shutil.rmtree(out, ignore_errors=True) if s.codec in SEQUENCES else out.unlink(missing_ok=True)
    progress(1.0)
    return out, risky


def write_markers(path, timing, ratio, frames, risky=(), skipped=0):
    """{"markers": [{"frame", "duration", "kind", "note"}]}: green 'repaired' runs, blue 'cut', cyan 'seam', red 'risky'."""
    import json

    def at(src):
        return min(frames - 1, max(0, round(timing.times[src] * ratio) - skipped))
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
