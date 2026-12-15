"""The Advanced effects, all off by default; same maths as the macOS app. Frames are (3, H, W) RGB 0-1 tensors."""
import bisect
import math
from dataclasses import dataclass

import numpy as np
import torch
import torch.nn.functional as F

from .analyze import ANALYSIS_WIDTH
from .media import Reader, frame_filter

LUMA = (0.2126, 0.7152, 0.0722)
GAUGES = {35: (1.0, 1.0), 16: (2.2, 0.85), 65: (0.7, 0.7)}  # film gauge: grain size in px at 1080 lines, strength


def luma(f):
    return LUMA[0] * f[0] + LUMA[1] * f[1] + LUMA[2] * f[2]


def grid(h, w, dev):
    return torch.meshgrid(torch.arange(h, device=dev, dtype=torch.float32), torch.arange(w, device=dev, dtype=torch.float32),
                          indexing="ij")


def sample(img, x, y):
    """Bilinear read of (C, H, W) at pixel positions x, y; positions outside hold the edge."""
    h, w = img.shape[1:]
    g = torch.stack((x * 2 / (w - 1) - 1, y * 2 / (h - 1) - 1), -1)[None].clamp(-1, 1)
    return F.grid_sample(img[None], g, mode="bilinear", padding_mode="zeros", align_corners=True)[0]


# Motion blur -----------------------------------------------------------------------------------------------------

def longest(v, kernel, stride=1, pad=0):
    """The longest vector of (2, H, W) in each window."""
    size = (v[0] ** 2 + v[1] ** 2)[None, None]
    _, i = F.max_pool2d(size, kernel, stride, pad, ceil_mode=stride != 1, return_indices=True)
    return v.reshape(2, -1)[:, i[0, 0].reshape(-1)].reshape(2, *i.shape[2:])


def motion_blur(f, v):
    """v: (2, H, W) motion during the shutter, in pixels. Reconstruction filter after McGuire et al. 2012, the faster of
    two pixels taken as in front: a moving object's streak spreads over the background, as with a real shutter."""
    _, h, w = f.shape
    r = max(3, int(math.sqrt(w * h / (960 * 540)) * 3))  # motion is soft at outlines: spread it outward a little
    v = longest(longest(v, (1, 2 * r + 1), 1, (0, r)), (2 * r + 1, 1), 1, (r, 0)) / 2
    length = torch.hypot(v[0], v[1])
    top = float(length.max())
    if top < 0.5:
        return f
    k = int(min(48, max(4, math.ceil(top))))
    v = v * (k / length.clamp(min=1e-6)).clamp(max=1)
    length = length.clamp(max=k)
    near = longest(longest(v, k, k), 3, 1, 1).repeat_interleave(k, 1).repeat_interleave(k, 2)[:, :h, :w]
    nl = torch.hypot(near[0], near[1])
    # About one sample per pixel of streak, up to 31; per-pixel jitter hides the steps that are left.
    samples = ((2 * nl).int() | 1).clamp(5, 31)
    ys, xs = grid(h, w, f.device)
    jitter = ((xs.long() * 73856093) ^ (ys.long() * 19349663)).bitwise_and(1023).float() / 1023 - 0.5
    lx = length.clamp(min=0.5)
    packed = torch.cat((f, length[None])).permute(1, 2, 0).reshape(-1, 4).contiguous()  # one read per sample: colour + length
    front, back = torch.zeros_like(f), f.clone()
    cover, bw = torch.zeros_like(nl), torch.ones_like(nl)
    spacing = 2 * nl / samples

    def inside(d, size):  # 1 within the streak, soft end
        t = ((d - 0.95 * size) / (0.1 * size).clamp(min=1e-6)).clamp(0, 1)
        return 1 - t * t * (3 - 2 * t)
    for s in range(int(samples.max())):
        t = (s + 0.5 + jitter) / samples * 2 - 1
        i = ((ys + near[1] * t).round().clamp(0, h - 1) * w + (xs + near[0] * t).round().clamp(0, w - 1)).long().reshape(-1)
        px = packed.index_select(0, i).reshape(h, w, 4).permute(2, 0, 1)
        px, ly, d = px[:3], px[3], t.abs() * nl
        use = (s < samples) & (t.abs() >= 1e-4)
        fr = (0.5 + (ly - lx) / 2).clamp(0, 1)  # 1: the sample is the faster (front) one
        a = fr * inside(d, ly) * spacing / (2 * ly.clamp(min=0.5)) * use
        b = (1 - fr) * inside(d, lx) * use
        cover += a
        bw += b
        front.addcmul_(px, a[None])
        back.addcmul_(px, b[None])
    out = torch.where(cover >= 1, front / cover.clamp(min=1e-6), front + (1 - cover) * back / bw)
    return torch.where(nl < 0.5, f, out)


# Calm boiling textures -------------------------------------------------------------------------------------------

def deflicker(f, pred, strength):
    """pred: this frame rebuilt from its neighbours by motion. Pixels move toward it only where the two agree closely,
    measured against this frame's own typical difference; real change is left alone."""
    d = luma(pred) - luma(f)
    flat = d.abs().reshape(-1)
    typical = float(flat[::max(1, flat.numel() // 20000)].cpu().median())
    s, tau = (0.75, max(0.004, 3 * typical)) if strength >= 2 else (0.5, max(0.003, 2 * typical))
    return f + s * torch.exp(-(d / tau) ** 2) * (pred - f)


# Colour jumps ----------------------------------------------------------------------------------------------------

def decode_small(info, w, every=1):
    """Small float frames (3, h, w) in G, B, R."""
    h = max(2, round(w * info.height / info.width) // 2 * 2)
    pick = f"select='not(mod(n\\,{every}))'," if every > 1 else ""
    vf = f"{pick}scale={w}:{h}:flags=area:in_color_matrix={info.matrix}:in_range={info.range},format=gbrpf32le"
    r = Reader(["-i", str(info.path), "-an", "-sn", "-fps_mode", "passthrough", "-vf", frame_filter(info, vf)], w * h * 12)
    try:
        while (b := r.read()) is not None:
            yield np.frombuffer(b, np.float32).reshape(3, h, w).astype(np.float64)
    finally:
        r.close()


def plane_means(info):
    """Per frame: mean of R, G, B, and how much the layout changed (brightness-normalised difference)."""
    means, shape, prev = [], [], None
    for f in decode_small(info, 64):
        m = f.mean((1, 2))
        g = f[0] / max(m[0], 1e-4)
        means.append(m[[2, 0, 1]])
        shape.append(0.0 if prev is None else float(np.abs(g - prev).mean()))
        prev = g
    return np.array(means), shape


def color_jump_gains(means, cuts, fps, shape=None, near=None):
    """Gains (frames, 3) that turn a sudden exposure or colour step that then holds (generation joins) into a ramp of
    about a second, and the steps found; None when there are none. near: look only around these frames."""
    n = len(means)
    if n <= 8:
        return None
    lm = np.log(np.maximum(means, 1e-4))
    d = np.vstack([np.zeros(3), np.diff(lm, axis=0)])
    size = np.abs(d).max(1)
    bounds = [0] + sorted(cuts) + [n]
    corr, jumps, win, ramp = np.zeros((n, 3)), [], 6, max(6, round(fps / 2))
    for i in range(1, n):
        if i in cuts or (near is not None and not any(abs(c - i) <= 3 for c in near)):
            continue
        k = bisect.bisect_right(bounds, i) - 1
        s0, s1 = bounds[k], bounds[k + 1] - 1
        if i - s0 < win or s1 - i < win - 1 or not 0.012 < size[i] < math.log(1.5):  # bigger: wipe, flash, light switch
            continue
        around = [j for j in range(i - win, i + win) if j != i and s0 < j <= s1]
        others = sorted(size[around])
        if size[i] <= 4 * others[len(others) // 2] or size[i] <= 1.5 * others[-1]:
            continue
        if shape is not None and shape[i] > max(0.02, 3 * sorted(shape[j] for j in around)[len(around) // 2]):
            continue  # the layout changed too: a cut or a real event
        before, after = lm[i - win:i].mean(0), lm[i:i + win].mean(0)
        if np.abs(after - before).max() <= 0.6 * size[i] or min(before.max(), after.max()) <= math.log(0.06):
            continue  # doesn't hold, or a fade to/from black
        jumps.append(i)
        lo, hi = max(s0, i - ramp), min(s1, i + ramp - 1)
        for j in range(lo, hi + 1):
            corr[j] += d[i] * ((j - lo + 0.5) / (hi - lo + 1) - (j >= i))
    return (np.exp(corr).astype(np.float32), jumps) if jumps else None


# Steady ----------------------------------------------------------------------------------------------------------

def steady_corrections(a, cuts, fps, width, share=0.01):
    """(frames, 2) shift in full-size pixels that moves each source frame onto a smoothed camera path, at most 1% of the
    width, so real moves pass through.
    ponytail: translation only; rotation or zoom wobble would need a similarity fit per frame."""
    n, out = a.count, np.zeros((a.count, 2))
    sigma = max(1.5, fps / 8)
    r = int(3 * sigma)
    kern = np.exp(-np.arange(-r, r + 1) ** 2 / (2 * sigma ** 2))
    bounds = [0] + sorted(cuts) + [n]
    for s, e in zip(bounds, bounds[1:]):
        if e - s > 2:
            step = np.array(a.shift[s:e], float)
            step[0] = 0
            path = step.cumsum(0)
            wide = np.pad(path, ((r, r), (0, 0)), mode="edge")
            for c in range(2):
                out[s:e, c] = np.convolve(wide[:, c], kern / kern.sum(), mode="valid") - path[:, c]
    cap = share * ANALYSIS_WIDTH
    return out.clip(-cap, cap) * width / ANALYSIS_WIDTH


def shift_frame(f, dx, dy, zoom=1.02):
    """Moves the frame inside a slight zoom, so no edge shows."""
    _, h, w = f.shape
    ys, xs = grid(h, w, f.device)
    return sample(f, (xs + 0.5 - w / 2) / zoom + w / 2 - 0.5 - dx, (ys + 0.5 - h / 2) / zoom + h / 2 - 0.5 - dy)


# Film grain ------------------------------------------------------------------------------------------------------

def add_grain(f, strength, seed, gauge=35):
    """Monochrome, new every frame, strongest in the mid-tones; 1.2 / 2.5 / 4.5% of full scale at mid-grey."""
    _, h, w = f.shape
    size, gain = GAUGES[gauge]
    cell = max(1.0, size * h / 1080)
    gen = torch.Generator(device=f.device).manual_seed(seed)
    gh, gw = max(2, math.ceil(h / cell) + 1), max(2, math.ceil(w / cell) + 1)
    g = (torch.rand(2, gh, gw, device=f.device, generator=gen).sum(0) - 1)[None]
    if cell > 1:  # bilinear up from the coarser grid: soft clumps
        ys, xs = grid(h, w, f.device)
        g = sample(g, xs / cell, ys / cell)
    g = F.pad(g[:, :h, :w][None], (1, 1, 1, 1), mode="replicate")[0, 0]
    g = 0.5 * g[1:-1, 1:-1] + 0.125 * (g[1:-1, :-2] + g[1:-1, 2:] + g[:-2, 1:-1] + g[2:, 1:-1])
    y = luma(f).clamp(0, 1)
    return f + (0.045, 0.025, 0.012)[3 - strength] * gain * 2 * g * (3.2 * y * (1 - y) + 0.2)


# Banding ---------------------------------------------------------------------------------------------------------

def deband(f):
    """Moves each pixel toward a wide smooth average, only where the two differ by under 1.6 code values: one-step bands
    become a ramp, edges and texture stay."""
    h = f.shape[1]
    r = max(4, h * 32 // 1080)
    a = f[None]
    for _ in range(2):
        a = F.avg_pool2d(F.pad(a, (r, r, 0, 0), mode="replicate"), (1, 2 * r + 1), 1)
        a = F.avg_pool2d(F.pad(a, (0, 0, r, r), mode="replicate"), (2 * r + 1, 1), 1)
    d = a[0] - f
    return f + d * (1 - d.abs() * 255 / 1.6).clamp(min=0)


# Match look ------------------------------------------------------------------------------------------------------

def ycc(r, g, b):
    y = LUMA[0] * r + LUMA[1] * g + LUMA[2] * b
    return y, b - y, r - y


def look_stats(info):
    """Mean and spread of luma, B-Y and R-Y over about 40 frames."""
    frames = [np.stack(ycc(f[2], f[0], f[1])).reshape(3, -1) for f in decode_small(info, 128, max(1, info.frames // 40))]
    if not frames:
        raise RuntimeError(f"Could not read the look of {info.path.name}")
    v = np.concatenate(frames, 1)
    return v.mean(1), v.std(1).clip(1e-4)


def look_transfer(own, ref):
    """Function that gives a frame the reference's mean and spread (gain kept within 0.6-1.6)."""
    gain = (ref[1] / own[1]).clip(0.6, 1.6)
    offset = ref[0] - own[0] * gain
    gain, offset = [float(x) for x in gain], [float(x) for x in offset]

    def apply(f):
        y, b, r = (c * k + o for c, k, o in zip(ycc(f[0], f[1], f[2]), gain, offset))
        r, b = r + y, b + y
        return torch.stack((r, (y - LUMA[0] * r - LUMA[2] * b) / LUMA[1], b))
    return apply


def self_test():
    m = np.array([[0.4 + 0.0005 * i, 0.3, 0.2] for i in range(60)])
    m[30:] *= 1.15
    gains, jumps = color_jump_gains(m, [], 24)
    assert jumps == [30] and np.abs(np.diff(np.log(gains[:, 0] * m[:, 0]))).max() < 0.02
    assert color_jump_gains(np.array([[0.5 * (1 - i / 70), 0.3, 0.2] for i in range(60)]), [], 24) is None  # a fade

    @dataclass
    class Shaky:
        count: int
        shift: list
    a = Shaky(48, [(0, 0)] + [(1 if i % 2 == 0 else -1, 0) for i in range(1, 48)])
    fixed = np.cumsum([s[0] for s in a.shift]) + steady_corrections(a, [], 24, ANALYSIS_WIDTH, 0.05)[:, 0]
    assert np.abs(np.diff(fixed)).max() < 0.25
    a.shift = [(0, 0)] + [(2, 0)] * 47
    assert abs(steady_corrections(a, [], 24, ANALYSIS_WIDTH, 0.05)[24, 0]) < 0.01  # a pan passes through
    bar = torch.zeros(3, 40, 120)
    bar[:, :, 50:70] = 1
    v = torch.zeros(2, 40, 120)
    v[0] = 8
    row = motion_blur(bar, v)[0, 20]
    assert 0.3 < float(row[50]) < 0.7 and float(row[60]) > 0.99 and float(row[40]) < 0.01 and abs(float(row.sum()) - 20) < 1
    grey = torch.full((3, 270, 480), 0.5)
    assert 0.004 < float(add_grain(grey, 1, 1).std()) < float(add_grain(grey, 3, 1).std()) < 0.05
    ramp = ((torch.linspace(0.3, 0.33, 480)[None, None] * 255).round() / 255).expand(3, 270, 480)
    assert len(deband(ramp)[0, 100].unique()) > 3 * len(ramp[0, 100].unique())
    print("effects self-test ok")
