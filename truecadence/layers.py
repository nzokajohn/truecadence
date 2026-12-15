"""Separate moving subjects (experimental): a fast subject smears the background around it, because one motion field has
to serve both. Here the subject is cut out of the two real frames, the background behind it comes from the neighbouring
frames, where that spot was free, and the subject goes back on top. Only the area around a subject changes, and only if
three checks say the cut-out can be trusted; everything else stays as RIFE made it."""
import math

import torch
import torch.nn.functional as F

from .effects import grid, sample

# The checks. Background: do the frames agree on it? Shape, colour: is the cut-out the same in both real frames?
# Measured on 23 frames of the city demo, 8 hand-made scenes, 50 random ones and a real shot with a moving camera.
AGREE, SHAPE, COLOUR = 0.02, 0.24, 0.10


def grow(a, r):
    """Each pixel takes the highest value within r pixels."""
    if r < 1:
        return a
    a = F.max_pool2d(a[None, None], (2 * r + 1, 1), 1, (r, 0))
    return F.max_pool2d(a, (1, 2 * r + 1), 1, (0, r))[0, 0]


def shrink(a, r):
    return -grow(-a, r)


def soften(a, r):
    return F.avg_pool2d(F.pad(a[None, None], (r,) * 4, mode="replicate"), 2 * r + 1, 1)[0, 0]


def read(img, x, y):
    """Values at x, y, and where those positions are inside the picture."""
    h, w = img.shape[-2:]
    return sample(img, x, y), (x >= 0) & (x <= w - 1) & (y >= 0) & (y <= h - 1)


def areas(free):
    """Connected areas of a small bool map, numbered from 1."""
    h, w = free.shape
    lab = torch.arange(1, h * w + 1, device=free.device, dtype=torch.float32).view(h, w) * free
    for i in range(600):
        new = grow(lab, 1) * free
        if i % 25 == 24 and torch.equal(new, lab):
            break
        lab = new
    return lab


def touching(seed, area):
    """The connected parts of area that touch seed."""
    h, w = area.shape
    s, q = (F.max_pool2d(z[None, None], 2, ceil_mode=True)[0, 0] for z in (seed * area, area))
    for i in range(400):
        new = torch.minimum(grow(s, 2), q)
        if i % 10 == 9 and torch.equal(new, s):
            break
        s = new
    return F.interpolate(s[None, None], scale_factor=2, mode="nearest")[0, 0, :h, :w] * area


def middle(stack, ok):
    """Median of (n, 3, h, w) over the frames where ok (n, h, w); 0 where there is none."""
    z = torch.where(ok[:, None], stack, torch.inf).sort(0)[0]
    i = ((ok.sum(0) - 1).clamp(min=0) // 2)[None, None].expand(1, 3, -1, -1)
    return z.gather(0, i)[0].nan_to_num(0, posinf=0)


class Layers:
    def __init__(self, interp):
        self.interp, self.found, self.cuts = interp, {}, {}
        self.used = 0

    def movers(self, a, b):
        """Compact areas moving unlike what surrounds them: [(mask halfway between a and b, the same grown
        a little, their motion)], and the motion of the whole picture."""
        h, w = a.shape[1:]
        flow, _ = self.interp.motion(a, b, 0.5)
        v, k = flow[2:] - flow[:2], self.k
        qh, qw = round(h / (4 * k)), round(w / (4 * k))
        q = F.adaptive_avg_pool2d(v[None].cpu(), (qh, qw))[0].to(v.device) / k  # MPS lacks it for uneven sizes
        g = torch.zeros(qh, qw, device=q.device)  # how fast the motion changes from place to place
        g[:, 1:-1] = (q[:, :, 2:] - q[:, :, :-2]).norm(dim=0)
        g[1:-1] = torch.maximum(g[1:-1], (q[:, 2:] - q[:, :-2]).norm(dim=0))
        lab, out = areas(g < 3), []
        ids, sizes = lab[lab > 0].unique(return_counts=True)
        for n, size in sorted(zip(ids.tolist(), sizes.tolist()), key=lambda z: -z[1])[:12]:
            m = lab == n
            ys, xs = torch.where(m)
            sides = int(ys.min() < 2) + int(ys.max() > qh - 3) + int(xs.min() < 2) + int(xs.max() > qw - 3)
            if not 12 < size < 0.3 * qh * qw or sides > 1:
                continue
            m = m.float()
            ring = (grow(m, 9) > 0) & (grow(m, 5) == 0) & (g < 3)
            if ring.sum() < 8:
                continue
            own, around = q[:, m > 0].median(1)[0], q[:, ring].median(1)[0]
            if (own - around).norm() > 10:
                m = F.interpolate(m[None, None], (h, w), mode="nearest")[0, 0]
                out.append((m, grow(m, round(8 * k)), (own * k).tolist()))
        return out, v

    def refine(self, a, b, mask, v):
        """The subject's step from a to b by matching its picture: RIFE underrates the fastest ones."""
        ys, xs = torch.where(shrink(mask, round(4 * self.k)) > 0.5)
        if len(ys) < 60:
            ys, xs = torch.where(mask > 0.5)
        pick = torch.linspace(0, len(ys) - 1, min(len(ys), 900), device=a.device).long()
        ys, xs = ys[pick].float()[None], xs[pick].float()[None]
        d = v
        for step, n in ((3 * self.k, 6), (self.k, 3), (0.34 * self.k, 3)):
            i = torch.arange(-n, n + 1, device=a.device).float()
            dy, dx = (z.reshape(-1, 1) for z in torch.meshgrid(i, i, indexing="ij"))
            tx, ty = d[0] + dx * step, d[1] + dy * step
            diff = sample(a, xs - tx / 2, ys - ty / 2) - sample(b, xs + tx / 2, ys + ty / 2)
            best = int((diff.abs().mean((0, 2)) + 4e-5 * (dx.abs() + dy.abs())[:, 0] * step / self.k).argmin())
            d = [float(tx[best]), float(ty[best])]
        return d

    def align(self, pieces, k):
        """The exact step between the two cut-outs: first their centres, then the best match."""
        (a, (ay, _, ax, _)), (b, (by, _, bx, _)) = pieces
        if min(a[3].sum(), b[3].sum()) < 1:
            return None

        def centre(p, x0, y0):
            y, x = grid(*p.shape[1:], p.device)
            return float((x * p[3]).sum() / p[3].sum()) + x0, float((y * p[3]).sum() / p[3].sum()) + y0
        (cx, cy), (dx, dy) = centre(a, ax, ay), centre(b, bx, by)
        d, (y, x) = [dx - cx, dy - cy], grid(*a.shape[1:], a.device)
        for step, n in ((3 * k, 3), (k, 2), (0.34 * k, 2)):
            best = None
            for j in range(-n, n + 1):
                for i in range(-n, n + 1):
                    e = d[0] + i * step, d[1] + j * step
                    s, ok = read(b, x + ax - bx + e[0], y + ay - by + e[1])
                    cost = float((a - s * ok).abs().mean())
                    if best is None or cost < best[0]:
                        best = cost, e
            d = list(best[1])
        return d

    def speeds(self, v, where, most=6):
        """The few speeds at which the background around a subject moves."""
        s = max(1, round(4 * self.k))
        q = v[:, ::s, ::s][:, where[::s, ::s] > 0].cpu() / self.k
        out, left, n = [], torch.ones(q.shape[1], dtype=torch.bool), q.shape[1]
        while len(out) < most and left.sum() > max(20, 0.02 * n):
            p = q[:, left]
            r, c = p.round().unique(dim=1, return_counts=True)
            m = r[:, c.argmax()]
            near = (p - m[:, None]).norm(dim=0) < 1.2
            m = p[:, near].median(1)[0] if near.any() else m
            out.append((m * self.k).tolist())
            left &= (q - m[:, None]).norm(dim=0) > 1.2
        return out

    def background(self, job, box, at):
        """The picture without subjects inside box at time `at`, and how far the frames disagree on it. Every spot takes
        the speed at which its neighbours in time agree best."""
        y0, y1, x0, x1 = box
        y, x = grid(y1 - y0, x1 - x0, job["frames"][0].device)
        y, x, k, best = y + y0, x + x0, self.k, None
        for c in job["speeds"]:
            seen, ok = [], []
            for z, t, hidden in zip(job["frames"], job["steps"], job["hidden"]):
                px, py = x + c[0] * (t - at), y + c[1] * (t - at)
                s, inside = read(z, px, py)
                for _, wide, v in job["movers"]:  # where a subject covers it in that frame
                    over, there = read(wide[None], px - v[0] * (t - 0.5), py - v[1] * (t - 0.5))
                    inside = inside & ~((over[0] > 0.5) & there)
                seen.append(s)
                ok.append(inside & (sample(hidden[None], px, py)[0] < 0.5))
            seen, ok = torch.stack(seen), torch.stack(ok)
            mid = middle(seen, ok)
            off = (seen - mid).abs().amax(1)
            near = torch.tensor([1 / (0.5 + abs(t - at)) for t in job["steps"]], device=x.device).view(-1, 1, 1) * ok
            apart = (off.clamp(max=0.3) * near).sum(0) / near.sum(0).clamp(min=1e-6)
            apart = torch.where(ok.sum(0) > 1, apart, torch.full_like(apart, 0.3))
            fits = near * (off < 0.08)
            i = fits.argmax(0)[None, None].expand(1, 3, -1, -1)  # the nearest frame that agrees, not an average: stays sharp
            s = torch.where(fits.amax(0) > 0, seen.gather(0, i)[0], mid)
            cost = soften(apart, round(4 * k)) + 0.25 * apart
            if best is None:
                best = [cost, s, apart]
            else:
                better = cost < best[0]
                best = [torch.where(better, n, o) for n, o in zip((cost, s, apart), best)]
        return best[1], best[2]

    def cut(self, frames, steps, i, names):
        """Everything about the pair frames[i], frames[i + 1] (times 0 and 1) that all its new frames share."""
        a, b, k = frames[i], frames[i + 1], self.k
        h, w = a.shape[1:]

        def movers(j):
            key = names[j], names[j + 1]
            if key not in self.found:
                self.found[key] = self.movers(frames[j], frames[j + 1])
            return self.found[key]
        mine, v = movers(i)
        if not mine:
            return []
        y, x = grid(h, w, a.device)
        hidden = [torch.zeros(h, w, device=a.device) for _ in frames]
        for j in range(len(frames) - 1):
            for m, _, d in movers(j)[0]:
                for n, t in ((j, 0.5), (j + 1, -0.5)):
                    s, ok = read(m[None], x + d[0] * t, y + d[1] * t)
                    hidden[n] = torch.maximum(hidden[n], grow(s[0] * ok, round(10 * k)))
        spots = torch.stack([m for m, _, _ in mine]).amax(0)
        mine = [(m, wide, self.refine(a, b, m, d)) for m, wide, d in mine]
        out, reach = [], round(36 * k)
        for n, (m, wide, d) in enumerate(mine):
            job = dict(frames=frames, steps=steps, hidden=hidden, movers=mine, v=d)
            job["speeds"] = self.speeds(v, (grow(m, round(60 * k)) > 0.5) & (grow(spots, round(14 * k)) < 0.5))
            if not job["speeds"]:
                continue
            ys, xs = torch.where(m > 0.5)
            far = reach + round(30 * k)
            pieces = []
            for t, z in ((0, a), (1, b)):
                dx, dy = d[0] * (t - 0.5), d[1] * (t - 0.5)
                box = (max(0, int(ys.min() + dy) - far), min(h, int(ys.max() + dy) + far),
                       max(0, int(xs.min() + dx) - far), min(w, int(xs.max() + dx) + far))
                if box[1] - box[0] < 64 or box[3] - box[2] < 64:
                    break
                here = (slice(None), slice(box[0], box[1]), slice(box[2], box[3]))
                behind, _ = self.background(job, box, t)
                z = z[here]
                diff = (z - behind).abs().amax(0)
                s, ok = read(m[None], x[here[1:]] - dx, y[here[1:]] - dy)
                seed = s[0] * ok
                solid = (diff > 0.1).float()
                solid = grow(shrink(shrink(grow(solid, 2), 2), 2), 2)
                solid = touching(seed, solid * grow(seed, reach))
                solid = shrink(grow(solid, round(5 * k)), round(5 * k))
                alpha = torch.maximum(shrink(solid, 1), ((diff - 0.02) / 0.2).clamp(0, 1) * grow(solid, 1))
                own = ((z - (1 - alpha) * behind) / alpha.clamp(min=0.1)).clamp(0, 1)
                own = torch.where(alpha > 0.98, z, own)
                pieces.append((torch.cat((own * alpha, alpha[None])), box))
            if len(pieces) < 2:
                continue
            job["pieces"] = pieces
            d = self.align(pieces, k)
            if not d:
                continue
            job["v"], mine[n] = d, (m, wide, d)  # job["movers"] is this same list
            if min(math.dist(d, c) for c in job["speeds"]) < 10 * k:  # part of the background after all
                continue
            box = self.box(job, 0.5, h, w)
            pa, pb = (self.place(p, d, t, 0.5, box) for p, t in zip(pieces, (0, 1)))
            size = torch.maximum(pa[3], pb[3]).sum()
            if size < 60 * k * k:
                continue
            shape = (pa[3] - pb[3]).abs().sum() / size
            colour = ((pa[:3] - pb[:3]).abs().mean(0) * torch.minimum(pa[3], pb[3])).sum() / size
            if shape <= SHAPE and colour <= COLOUR:
                job["off"] = float(shape + colour)
                out.append(job)
        # The same subject can be found twice, in two parts: keep the better cut-out.
        kept = []
        for job in sorted(out, key=lambda j: j["off"]):
            p, box = job["pieces"][0]
            if all(torch.minimum(p[3], self.place(o["pieces"][0], o["v"], 0, 0, box)[3]).sum()
                   < 0.3 * torch.minimum(p[3].sum(), o["pieces"][0][0][3].sum()) for o in kept):
                kept.append(job)
        return kept

    def box(self, job, t, h, w):
        """The area a subject's new frame at t may change."""
        sides = []
        for (p, (y0, y1, x0, x1)), at in zip(job["pieces"], (0, 1)):
            dx, dy = job["v"][0] * (t - at), job["v"][1] * (t - at)
            sides.append((y0 + dy, y1 + dy, x0 + dx, x1 + dx))
        return (max(0, int(min(s[0] for s in sides))), min(h, math.ceil(max(s[1] for s in sides))),
                max(0, int(min(s[2] for s in sides))), min(w, math.ceil(max(s[3] for s in sides))))

    def place(self, piece, v, at, t, box):
        """The cut-out from time `at`, moved to time t, inside box."""
        p, (y0, _, x0, _) = piece
        y, x = grid(box[1] - box[0], box[3] - box[2], p.device)
        s, ok = read(p, x + box[2] - x0 + v[0] * (at - t), y + box[0] - y0 + v[1] * (at - t))
        return s * ok

    @torch.no_grad()
    def __call__(self, img, frames, steps, i, names, t):
        """img: RIFE's new frame at t between frames[i] (time 0) and frames[i + 1] (time 1). frames: those two and their
        neighbours in the same shot; steps: their times; names: their frame numbers."""
        h, w = img.shape[1:]
        self.k = k = max(1.0, math.sqrt(w * h / self.interp.AREA))  # sizes below are for 960x540
        key = tuple(names), i
        if key not in self.cuts:
            self.cuts = {key: self.cut(frames, steps, i, names)}
            self.found = {n: f for n, f in self.found.items() if n[0] >= names[0]}
        for job in self.cuts[key]:
            box = self.box(job, t, h, w)
            if box[1] - box[0] < 64 or box[3] - box[2] < 64:
                continue
            pa, pb = (self.place(p, job["v"], at, t, box) for p, at in zip(job["pieces"], (0, 1)))
            both = torch.maximum(pa[3], pb[3])
            behind, apart = self.background(job, box, t)
            work = grow(both, round(24 * k))
            free = work * (grow(both, 1) < 0.5)
            if (apart * free).sum() / free.sum().clamp(min=1) > AGREE:
                continue
            new = self.interp(behind * (1 - pa[3]) + pa[:3], behind * (1 - pb[3]) + pb[:3], t)
            edge = soften(work, round(6 * k))
            here = (slice(None), slice(box[0], box[1]), slice(box[2], box[3]))
            img[here] = img[here] * (1 - edge) + new * edge
            self.used += 1
        return img
