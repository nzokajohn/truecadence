"""Per-frame measurements at 192 px wide; index i describes the change from frame i-1 to frame i (index 0 is 0).
Same method and numbers as the macOS app's Analyzer.swift."""
import math
from dataclasses import dataclass, field

import numpy as np
import torch

from .media import ClipInfo, gray_frames

ANALYSIS_WIDTH = 192
R = 20           # block search radius (px at 192 wide ~ 200 px/frame at 1080p)
B = 8            # block size
SIDE = 2 * R + 1


@dataclass
class Analysis:
    info: ClipInfo
    count: int = 0
    diff: list = field(default_factory=lambda: [0.0])       # mean abs gray difference (0-255)
    step: list = field(default_factory=lambda: [0.0])       # mean motion, px at analysis width
    residual: list = field(default_factory=lambda: [0.0])   # share of difference motion can't explain (~1 at cuts)
    hist_dist: list = field(default_factory=lambda: [0.0])  # Bhattacharyya distance of gray histograms
    ratio: list = field(default_factory=list)                # where frame i sits between i-1 and i+1 (NaN = unknown)
    brightness: list = field(default_factory=list)
    ncc: list = field(default_factory=lambda: [1.0])        # layout correlation with the previous frame
    skip_diff: list = field(default_factory=lambda: [0.0])  # gray difference of frame i against i-2
    shift: list = field(default_factory=lambda: [(0.0, 0.0)])  # how the whole picture moved (x, y), px at analysis width
    subject: list = field(default_factory=list)              # (x, y) centre of what moves in front of a still background


def _round(x):  # Swift .rounded(): half away from zero
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


class Blocks:
    """Blocks laid on `cur` (textured ones only), matched into `ref` by SAD, with sub-pixel refinement."""

    def __init__(self, ref: np.ndarray, cur: np.ndarray):
        h, w = cur.shape
        margin = min(R, (h - B) // 2, (w - B) // 2)
        nby, nbx = (h - 2 * margin) // B, (w - 2 * margin) // B
        y0 = x0 = margin
        c = cur.astype(np.float32)
        blk = c[y0:y0 + nby * B, x0:x0 + nbx * B].reshape(nby, B, nbx, B)
        s, s2 = blk.sum((1, 3)), (blk ** 2).sum((1, 3))
        textured = s2 / 64 - (s / 64) ** 2 >= 20
        # SAD for every offset at once: padded ref (NaN outside the frame = no match there).
        pr = torch.full((h + 2 * R, w + 2 * R), float("nan"))
        pr[R:R + h, R:R + w] = torch.from_numpy(ref.astype(np.float32))
        ct = torch.from_numpy(c[y0:y0 + nby * B, x0:x0 + nbx * B])
        st = pr.stride()
        win = pr.as_strided((SIDE, SIDE, nby * B, nbx * B), (st[0], st[1], st[0], st[1]),
                            storage_offset=y0 * st[0] + x0 * st[1])
        sad = (win - ct).abs().reshape(SIDE, SIDE, nby, B, nbx, B).sum((3, 5))      # (dy, dx, by, bx)
        sad = sad.permute(2, 3, 0, 1).reshape(nby, nbx, SIDE * SIDE).numpy()
        sad = np.where(np.isnan(sad), np.inf, sad)
        self.sad = sad[textured]                                                     # (n, SIDE*SIDE)
        n = len(self.sad)
        best_i = self.sad.argmin(1)
        best = self.sad[np.arange(n), best_i]
        zero_i = R * SIDE + R
        zero = self.sad[:, zero_i]
        best_i = np.where(zero == best, zero_i, best_i)  # ties go to "no motion"
        iy, ix = best_i // SIDE - R, best_i % SIDE - R

        def sub(m, cc, p):
            ok = np.isfinite(m) & np.isfinite(p)
            den = np.where(ok, m - 2 * cc + p, 0)
            v = np.where(den > 0, np.clip((m - p) / np.where(den > 0, 2 * den, 1), -0.5, 0.5), 0)
            return np.where(ok, v, 0)
        rows = np.arange(n)
        fx, fy = ix.astype(np.float64), iy.astype(np.float64)
        mx = np.abs(ix) < R
        fx[mx] += sub(self.sad[rows[mx], best_i[mx] - 1], best[mx], self.sad[rows[mx], best_i[mx] + 1])
        my = np.abs(iy) < R
        fy[my] += sub(self.sad[rows[my], best_i[my] - SIDE], best[my], self.sad[rows[my], best_i[my] + SIDE])
        # Dominant gradient direction (structure tensor) of each block.
        gx = np.zeros_like(c); gy = np.zeros_like(c)
        gx[:, 1:-1] = c[:, 2:] - c[:, :-2]
        gy[1:-1, :] = c[2:, :] - c[:-2, :]

        def bsum(a):
            return a[y0:y0 + nby * B, x0:x0 + nbx * B].reshape(nby, B, nbx, B).sum((1, 3))[textured].astype(np.float64)
        gxx, gxy, gyy = bsum(gx * gx), bsum(gx * gy), bsum(gy * gy)
        ang = 0.5 * np.arctan2(2 * gxy, gxx - gyy)
        self.nx, self.ny = np.cos(ang), np.sin(ang)
        # Unique: no equally good match more than 1 px away.
        tol = best * 1.1 + 64
        oy = (np.arange(SIDE * SIDE) // SIDE - R)[None, :]
        ox = (np.arange(SIDE * SIDE) % SIDE - R)[None, :]
        far = (np.abs(oy - iy[:, None]) > 1) | (np.abs(ox - ix[:, None]) > 1)
        self.unique = ~((self.sad <= tol[:, None]) & far).any(1)
        self.fx, self.fy, self.best, self.zero = fx, fy, best, zero

    def __len__(self):
        return len(self.fx)

    def summarize(self):
        if len(self) == 0:
            return 0.0, 0.0
        mx, my = float(np.median(self.fx)), float(np.median(self.fy))
        m_idx = (_round(my) + R) * SIDE + (_round(mx) + R)
        at = self.sad[:, m_idx]
        snap = np.isfinite(at) & (at <= self.best * 1.1 + 64)
        fx, fy = np.where(snap, mx, self.fx), np.where(snap, my, self.fy)
        step = float(np.mean(np.sqrt(fx * fx + fy * fy)))
        res = float(self.best.sum() / max(self.zero.sum(), 64 * 3 * len(self)))
        return step, res


def time_ratio(back: Blocks, fwd: Blocks) -> float:
    """Where frame k sits between k-1 and k+1, voted by blocks along their own gradient direction."""
    if back is None or len(back) != len(fwd) or len(back) == 0:
        return math.nan
    pb = -(back.fx * back.nx + back.fy * back.ny)
    pf = fwd.fx * back.nx + fwd.fy * back.ny
    total = pb + pf
    ok = np.abs(total) >= 0.5
    r = np.where(ok, pb / np.where(ok, total, 1), -1)
    votes = r[ok & (r > 0) & (r < 1)]
    if len(votes) < 8:
        return math.nan
    m = float(np.median(votes))
    return m if float(np.median(np.abs(votes - m))) <= 0.12 else math.nan


def reduce4(f, w, h):
    rw, rh = w // 4, h // 4
    return f[:rh * 4, :rw * 4].astype(np.float64).reshape(rh, 4, rw, 4).sum((1, 3)).ravel()


def correlation(a, b):
    a, b = a - a.mean(), b - b.mean()
    aa, bb = (a * a).sum(), (b * b).sum()
    return float((a * b).sum() / math.sqrt(aa * bb)) if aa > 0 and bb > 0 else 1.0


def histogram(px):
    return np.bincount(px.ravel() >> 3, minlength=32) / px.size


class SubjectTracker:
    """Where the moving subject is, when the camera stands still: the background is the median of 9 frames around
    (every 4th, up to 16 each way, never across a big change), the subject is what differs from it, its place the
    weighted centre of that. Precise to a fraction of a pixel even for a subject a few pixels wide, which the 8 px
    blocks can't follow. (nan, nan) = no such subject in this frame."""
    REACH, EVERY = 16, 4

    def __init__(self):
        self.seg, self.first, self.done, self.out = [], 0, 0, []  # frames of this stretch, kept 2 x REACH back
        self.begin = 0

    def add(self, g, new_stretch):
        if new_stretch:
            self.flush()
        self.seg.append(g)
        # Wait for the frames ahead (and, at the start of a stretch, for a full set of 9).
        while max(self.done + self.REACH, self.begin + 2 * self.REACH + self.EVERY) < self.first + len(self.seg):
            self._place()

    def flush(self):
        while self.done < self.first + len(self.seg):
            self._place()
        self.seg, self.first, self.begin = [], self.done, self.done

    def _place(self):
        k, lo, hi = self.done, self.first, self.first + len(self.seg) - 1
        idx = [i for i in range(k - self.REACH, k + self.REACH + 1, self.EVERY) if lo <= i <= hi]
        # Near an end of the stretch the window moves inward, so the background always rests on 9 frames.
        while len(idx) < 9 and idx[-1] + self.EVERY <= hi:
            idx.append(idx[-1] + self.EVERY)
        while len(idx) < 9 and idx[0] - self.EVERY >= lo:
            idx.insert(0, idx[0] - self.EVERY)
        self.done += 1
        if len(idx) < 9:
            self.out.append((math.nan, math.nan, 0.0))
        else:
            cur = self.seg[k - lo].astype(np.int16)
            bg = np.partition(np.stack([self.seg[i - lo] for i in idx]), 4, axis=0)[4].astype(np.int16)
            w = np.maximum(np.abs(cur - bg) - 8, 0).astype(np.float64)
            mass, share = float(w.sum()), float((w > 0).mean())
            if mass < 60 or share > 0.15:  # nothing there, or the whole picture moves
                self.out.append((math.nan, math.nan, 0.0))
            else:
                ys, xs = np.arange(w.shape[0]), np.arange(w.shape[1])
                self.out.append((float((w.sum(0) * xs).sum() / mass), float((w.sum(1) * ys).sum() / mass), mass))
        drop = self.done - 2 * self.REACH - self.EVERY - self.first
        if drop > 0:
            del self.seg[:drop]
            self.first += drop


def analyze(info: ClipInfo, progress=lambda p: None, cancel=lambda: False, every=1) -> Analysis:
    """every: read only every n-th frame (checking a result that has n times the source's frames)."""
    w = ANALYSIS_WIDTH
    h = max(32, _round(w * info.height / info.width / 2) * 2)
    dec = gray_frames(info, w, h, every)
    a = Analysis(info)
    prev = prev2 = prev_hist = prev_back = None
    track = SubjectTracker()
    try:
        while (data := dec.read()) is not None:
            if cancel():
                raise RuntimeError("Cancelled")
            cur = np.frombuffer(data, np.uint8).reshape(h, w)
            hist = histogram(cur)
            a.brightness.append(float(cur.sum()) / (255 * cur.size))
            if prev is not None:
                a.ncc.append(correlation(reduce4(prev, w, h), reduce4(cur, w, h)))
                back, fwd = Blocks(prev, cur), Blocks(cur, prev)
                step, res = back.summarize()
                u = back.unique
                a.shift.append((-float(np.median(back.fx[u])), -float(np.median(back.fy[u]))) if u.sum() >= 8 else (0.0, 0.0))
                a.ratio.append(math.nan if prev_back is None else time_ratio(prev_back, fwd))
                prev_back = back
                a.diff.append(float(np.abs(prev.astype(np.int16) - cur).mean()))
                a.step.append(step)
                a.residual.append(res)
                bc = float(np.sqrt(prev_hist * hist).sum())
                a.hist_dist.append(math.sqrt(max(0.0, 1 - bc)))
                a.skip_diff.append(0.0 if prev2 is None else float(np.abs(prev2.astype(np.int16) - cur).mean()))
            track.add(cur, a.count > 0 and (a.hist_dist[-1] > 0.2 or a.diff[-1] > 15))
            prev2, prev, prev_hist = prev, cur, hist
            a.count += 1
            if a.count % 8 == 0:
                progress(min(1.0, a.count / max(1, info.frames)))
    finally:
        dec.close()
    a.ratio.append(math.nan)
    track.flush()
    a.subject = track.out
    if a.count < 2:
        raise RuntimeError("Clip has fewer than 2 frames.")
    progress(1.0)
    return a
