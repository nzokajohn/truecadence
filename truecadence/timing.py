"""Where each source frame really belongs in time, and the output frame plan. Port of the macOS app's Planner.swift."""
import math
from dataclasses import dataclass, field


@dataclass
class Timing:
    times: list                                     # true time of each source frame, in source-frame units
    cuts: list = field(default_factory=list)        # first frame of each new shot (never blended across)
    duplicates: list = field(default_factory=list)  # repeats inside moving shots (replaced by real in-betweens)
    retimed: list = field(default_factory=list)     # early/late frames moved back onto an even clock
    holds: list = field(default_factory=list)       # deliberate freezes (4+ identical frames), left as they are
    glitches: list = field(default_factory=list)    # one-frame glitches, rebuilt from the neighbours
    still_head: int = 0
    still_tail: int = 0
    seams: list = field(default_factory=list)       # generation-extension joins (picture jumps ahead)


def median(v):
    if not v:
        return 0.0
    s = sorted(v)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def follow_subject(a, s, e):
    """Motion and timing votes from the tracked subject, for a shot the block matcher can't judge (a small subject in
    front of a still background). Returns (step, ratio) by frame, or None when there is no such subject."""
    if len(getattr(a, "subject", ())) != a.count or e - s < 24:
        return None
    if sum(math.isfinite(a.ratio[k]) for k in range(s, e)) > 0.3 * (e - s):
        return None  # the blocks see the motion: they know better
    pos = {k: a.subject[k] for k in range(s, e) if math.isfinite(a.subject[k][0])}
    for k in list(pos):  # subject entering, leaving or half hidden: its centre isn't its place
        near = [a.subject[j][2] for j in range(max(s, k - 4), min(e, k + 5)) if a.subject[j][2] > 0]
        if abs(pos[k][2] - median(near)) > 0.25 * median(near):
            del pos[k]
    if len(pos) < 0.6 * (e - s):
        return None
    d = {k: (pos[k][0] - pos[k - 1][0], pos[k][1] - pos[k - 1][1]) for k in pos if k - 1 in pos}
    step = {k: math.hypot(*v) for k, v in d.items()}
    moving = [v for v in step.values() if v > 0.1]
    for k in [k for k, v in step.items() if v > 4 * median(moving)]:  # not a move: another subject, or it left and came back
        del step[k], d[k]
    if len(moving) < 0.3 * (e - s) or median(moving) < 0.4:
        return None
    ratio = {}
    second = {k: (d[k + 1][0] - d[k][0], d[k + 1][1] - d[k][1]) for k in d if k + 1 in d}
    for k in second:
        # Real acceleration (a bounce's arc) also makes the two steps unequal: take out the usual change of pace around.
        near = [second[j] for j in range(k - 4, k + 5) if j in second]
        ax, ay = median([v[0] for v in near]), median([v[1] for v in near])
        bx, by = d[k][0] + ax / 2, d[k][1] + ay / 2
        fx, fy = d[k + 1][0] - ax / 2, d[k + 1][1] - ay / 2
        tx, ty = bx + fx, by + fy
        total = math.hypot(tx, ty)
        if total < 0.5 or math.hypot(ax, ay) > 0.3 * total:
            continue
        r = (bx * tx + by * ty) / total ** 2
        side = abs(bx * ty - by * tx) / total ** 2  # off its own path: a bounce or turn, not a timing question
        if 0 < r < 1 and side < 0.1:
            ratio[k] = r
    # Several subjects (or one that keeps changing shape) shift the common centre at random: then it can't judge timing.
    usual = median(moving)
    going = [k for k in second if min(step[k], step[k + 1]) > 0.1 * usual]
    off = [abs(ratio[k] - 0.5) for k in going if k in ratio]
    if len(going) >= 12 and (len(off) < 0.6 * len(going) or median(off) > 0.03):
        return None
    return step, ratio


def compute_timing(a, sensitivity=1.0, rebuild=(), keep=(), cuts=(), no_cuts=(), repeats=()) -> Timing:
    """Marks by hand, in source frames. rebuild: (in, out) pairs, both kept, every frame between them made new; keep:
    leave as it is; cuts: a new shot starts here; no_cuts: a found cut that isn't one; repeats: replace with a new frame."""
    sens = min(4.0, max(0.5, sensitivity))
    n = a.count
    t = Timing(times=[float(i) for i in range(n)])
    if n < 2:
        return t
    diff, step, residual, hist = a.diff, a.step, a.residual, a.hist_dist

    # 0. One-frame glitches: unlike both neighbours, which are alike; a flash (same layout) stays.
    if len(a.skip_diff) == n:
        for k in range(2, max(2, n - 2)):
            via = min(diff[k], diff[k + 1])
            around = [diff[j] for j in range(max(1, k - 8), min(n - 1, k + 9) + 1) if j not in (k, k + 1)]
            flash = len(a.ncc) == n and a.ncc[k] > 0.8 and a.ncc[k + 1] > 0.8
            if via > max(4, 3 * a.skip_diff[k + 1]) and via > 3 * median(around) and not flash:
                t.glitches.append(k)
    t.glitches = [g for g in t.glitches if g not in keep]
    glitchy = {x for g in t.glitches for x in (g, g + 1)}

    # 1. Cuts.
    light_changes = []
    for i in range(1, n):
        if i in glitchy:
            continue
        near = [j for j in range(max(1, i - 8), min(n - 1, i + 8) + 1) if j != i]
        md = median([diff[j] for j in near])
        spike = residual[i] > max(0.5, 2.5 * median([residual[j] for j in near])) and diff[i] > max(8, 2.5 * md)
        before = diff[i - 1] if i > 1 else 0
        after = diff[i + 1] if i + 1 < n else 0
        isolated = diff[i] > 2 * max(before, after)
        explode = diff[i] > max(15, 20 * md) and (residual[i] > 0.3 or hist[i] > 0.2)
        hb = hist[i - 1] if i > 1 else 0
        ha = hist[i + 1] if i + 1 < n else 0
        fast_cut = diff[i] > max(15, 1.8 * max(before, after)) and hist[i] > max(0.1, 2.5 * max(hb, ha))
        dark = (len(a.brightness) == n and len(a.ncc) == n and max(a.brightness[i - 1], a.brightness[i]) < 0.12
                and hist[i] > 0.2 and residual[i] > 0.6 and a.ncc[i] < 0.5)
        strong = spike or explode or dark or (hist[i] > 0.35 and isolated)
        same_layout = len(a.ncc) == n and a.ncc[i] > 0.6
        if fast_cut and same_layout and not strong:
            light_changes.append(i)
        if (strong or (fast_cut and not same_layout)) and i - (t.cuts[-1] if t.cuts else -10) >= 2:
            t.cuts.append(i)

    if cuts or no_cuts:
        t.cuts = sorted(set(t.cuts) - set(no_cuts) | {c for c in cuts if 0 < c < n})

    # 2. Per shot.
    bounds = [0] + t.cuts + [n]
    for si in range(len(bounds) - 1):
        s, e = bounds[si], bounds[si + 1]
        if e - s < 4:
            continue

        # Shot's noise floor (10th percentile change): a small subject moving on a still background changes little,
        # but still far more than the floor, so it isn't taken for a repeat.
        shot = sorted(diff[s + 1:e])
        floor = 4 * max(shot[len(shot) // 10], 0.02)
        change_mid = median(shot)
        if floor > change_mid > 0.08:  # few repeats, small steady change: the 10th percentile is normal motion, not noise
            floor = 0.25 * change_mid

        # A small subject in front of a still background: judge the shot by the subject's own motion.
        subject = follow_subject(a, s, e)
        step, ratio = a.step, a.ratio
        if subject:
            usual = median([v for v in subject[0].values() if v > 0.1])
            step = [subject[0].get(k, usual) for k in range(n)]
            ratio = [subject[1].get(k, math.nan) for k in range(n)]

        def is_dup(k):
            if subject:
                return (k not in subject[0] or step[k] < 0.05 * max(1.0, usual)) and diff[k] < 0.25 * change_mid
            return diff[k] < floor and (diff[k] < 0.6 or (step[k] < 0.03 and diff[k] < 3))
        if s == 0:
            k = 1
            while k < e and is_dup(k):
                k += 1
            if k - 1 >= 3 and k < e - 4:
                t.still_head = k - 1
        if e == n:
            k = n - 1
            while k > s and is_dup(k):
                k -= 1
            if n - 1 - k >= 3 and k > s + 4:
                t.still_tail = n - 1 - k

        def local_pace(k):
            lo, hi = max(s + 1, k - 6), min(e - 1, k + 6)
            return sum(step[lo:hi + 1]) / (hi - lo + 1)

        protected = set()
        k = s + 1
        while k < e:
            if not is_dup(k):
                k += 1
                continue
            j = k
            while j < e and is_dup(j):
                j += 1
            if j - k >= 3:
                protected.update(range(k, j))
                t.holds.append((k - 1, j - 1))
            k = j
        protected.update(k for k in range(s + 1, e) if hist[k] > 0.2)
        if subject:
            protected.update(k for k in range(s + 1, e) if k not in subject[0] and not is_dup(k))  # not readable there
        for c in light_changes:
            protected.update(k for k in range(c - 2, c + 3) if s < k < e)

        def frozen(k):
            near = sorted(diff[j] for j in range(k - 4, k + 5) if j != k and s < j < e)
            if len(near) < 4:
                return False
            med = near[len(near) // 2]
            return med >= (4 * 0.02 if subject else min(1.0, floor)) and diff[k] < 0.2 * sens * med

        real = [s]
        glitch_set = set(t.glitches)
        for k in range(s + 1, e):
            pace = local_pace(k)
            if k in glitch_set:
                continue
            if is_dup(k) and k not in protected and ((pace >= 0.5 / sens and step[k] < 0.15 * sens * pace) or frozen(k)):
                t.duplicates.append(k)
            else:
                real.append(k)
        m = len(real) - 1
        if m < 2:
            continue
        gap = [float(real[i + 1] - real[i]) for i in range(m)]
        motion = [sum(step[real[i] + 1:real[i + 1] + 1]) for i in range(m)]
        change = motion if subject else [sum(diff[real[i] + 1:real[i + 1] + 1]) for i in range(m)]
        in_hold = [real[i + 1] in protected for i in range(m)]

        dev = [0.0] * m
        dev_pix = [0.0] * m
        for i in range(m):
            if in_hold[i]:
                continue
            win = [j for j in range(max(0, i - 3), min(m - 1, i + 3) + 1) if not in_hold[j]]
            gaps = sum(gap[j] for j in win)
            pace = sum(motion[j] for j in win) / gaps
            pace_pix = sum(change[j] for j in win) / gaps
            if pace >= 0.5:
                dev[i] = motion[i] / pace - gap[i]
            if pace_pix > 0:
                dev_pix[i] = change[i] / pace_pix - gap[i]

        dev_speed = list(dev)
        if subject:
            # One subject really speeds up and slows down (a bounce), so a single gap's speed says little about timing.
            # A rate conversion repeats its pattern: the usual motion of gaps of the same length, around, is the measure.
            for i in range(m):
                peers = [j for j in range(max(0, i - 12), min(m - 1, i + 12) + 1) if not in_hold[j]]
                same = [dev_speed[j] for j in peers if gap[j] == gap[i]]
                regular = len(same) >= 4 and len(peers) - len(same) >= 4
                dev[i] = median(same) if regular and not in_hold[i] else 0.0
        limit = [0.3 / sens] * m
        eqs = []
        if len(ratio) == n:
            for i in range(1, m):
                if real[i + 1] == real[i] + 1 and not in_hold[i - 1] and not in_hold[i]:
                    r = ratio[real[i]]
                    if math.isfinite(r):
                        eqs.append((i, r))
        if eqs:
            off = sorted(abs(r - 0.5) for _, r in eqs)
            finest = max(6 * median(off), 3 * off[len(off) * 9 // 10]) if subject else 0.0  # never finer than the tracking itself
            x = solve_times([float(v) for v in real], eqs)
            covered = [False] * m
            for i, _ in eqs:
                covered[i - 1] = covered[i] = True
            for i in range(m):
                if covered[i]:
                    dev[i] = x[i + 1] - x[i]
                    limit[i] = max(limit[i], finest)

        shift = [0.0] * (m + 1)
        # Dropped-frame cadence (AI clips made at 30 fps and cut down to 24: every 4th step moves about twice as far,
        # over and over). Each step is a third of a frame off at most, so the per-gap limits above never act on it,
        # yet it judders all the way through. Where the rhythm is confirmed, the timing comes from the rhythm itself
        # (one long step, the rest short), not from each noisy reading: no frame moves by a whole frame or more, real
        # speed changes are kept, and the steps cancel within each period, so sync never drifts.
        for lo, hi, p, phase, long in cadence_regions(motion, gap, in_hold):
            unit = p / (p - 1 + long)
            target = [0.0 if gap[q] != 1 else (long if q % p == phase else 1) * unit - 1 for q in range(lo, hi + 1)]
            c = even_out(target, 0.01, lo > 0, hi + 1 < m)
            for q, v in enumerate(c):
                shift[lo + q] = v
            for q in range(lo, hi + 1):
                dev[q] = 0.0  # handled: the run logic below leaves these gaps alone
            t.retimed += [real[q] for q in range(lo, hi + 2) if abs(shift[q]) > 0.05]

        def leaps(i):
            """One long step between normal ones: the frame before it sits early, the one after it late. On a tracked
            subject that tells a jump from a lasting change of speed (one vote only), even while it speeds up."""
            return bool(subject) and 0 < i < m - 1 and gap[i - 1] == gap[i] == gap[i + 1] == 1 and ratio[real[i]] < 0.42 and ratio[real[i + 1]] > 0.58

        def burst_window(i, j, net, witnessed):
            speed_net = sum(dev_speed[i:j + 1])
            leap = i == j and leaps(i)
            if not (j - i < 3 and net >= 0.4 / sens and witnessed and (leap or speed_net >= 0.6 / sens)):
                return None
            if len(ratio) == n:
                c = real[j + 1]
                r = [ratio[q] for q in range(c - 12, c + 13) if s < q < e and math.isfinite(ratio[q])]
                if len(r) >= 16:
                    mean = sum(r) / len(r)
                    r = [v - mean for v in r]

                    def corr(lag):
                        xs, ys = r[:-lag], r[lag:]
                        xy = sum(p * q for p, q in zip(xs, ys))
                        xx, yy = sum(p * p for p in xs), sum(q * q for q in ys)
                        return xy / math.sqrt(xx * yy) if xx > 0 and yy > 0 else 0
                    if any(corr(lag) >= 0.8 for lag in range(2, 7)):
                        return None

            def pace_of(rng):
                g = [q for q in rng if 0 <= q < m and not in_hold[q]]
                if len(g) < 4:
                    return None
                return sum(motion[q] for q in g) / sum(gap[q] for q in g)
            # A tracked subject is read precisely and often speeds up or slows down by itself: compare right around.
            reach = 4 if subject else 6
            before, after = pace_of(range(i - reach, i)), pace_of(range(j + 1, j + 1 + reach))
            if before is None or after is None or min(before, after) < 0.5 or max(before, after) / min(before, after) >= (2.5 if leap else 1.4):
                return None
            lo, hi = i, j
            while lo > 0 and i - lo < 12 and not in_hold[lo - 1]:
                lo -= 1
            while hi < m - 1 and hi - j < 12 and not in_hold[hi + 1]:
                hi += 1
            excess = sum(motion[i:j + 1]) / ((before + after) / 2) - sum(gap[i:j + 1])
            return (lo, hi, max(1.0, excess / net)) if i - lo >= 4 and hi - j >= 4 else None

        i = 0
        while i < m:
            if abs(dev[i]) < limit[i]:
                i += 1
                continue
            j = i
            while j + 1 < m and abs(dev[j + 1]) >= limit[j + 1]:
                j += 1
            run = dev[i:j + 1]
            net, size = abs(sum(run)), sum(abs(v) for v in run)
            witnessed = sum(dev[q] * dev_pix[q] for q in range(i, j + 1)) > 0
            balanced = len(run) >= 2 and net < max(0.35, 0.3 * size) and witnessed
            # Above 2x sensitivity a jump's run picks up tiny neighbours (under 0.15 of a frame) that can make it
            # look balanced: judge it by its strong part. Up to 2x every part is that strong, so nothing changes.
            bi, bj = i, j
            while bi < bj and abs(dev[bi]) < 0.15:
                bi += 1
            while bj > bi and abs(dev[bj]) < 0.15:
                bj -= 1
            peak = max(range(i, j + 1), key=lambda q: dev[q])
            if leaps(peak):
                bi = bj = peak
            strong = dev[bi:bj + 1]
            jump = not (len(strong) >= 2 and abs(sum(strong)) < max(0.35, 0.3 * sum(abs(v) for v in strong)))
            w = burst_window(bi, bj, sum(strong), witnessed) if jump or not balanced else None
            if balanced and not w:
                c = even_out(run, 0.1, i > 0, j + 1 < m)
                for q, v in enumerate(c):
                    shift[i + q] = v
                t.retimed += [real[q] for q in range(i, j + 2) if abs(shift[q]) > 0.05]
            else:
                if w:
                    lo, hi, scale = w
                    c = even_out([dev[q] * scale if bi <= q <= bj else 0.0 for q in range(lo, hi + 1)], 0.001, True, True)
                    for q, v in enumerate(c):
                        shift[lo + q] = v
                    t.retimed += [real[q] for q in range(lo, hi + 2) if abs(shift[q]) > 0.05]
                    t.seams.append(real[bj + 1])
            i = j + 1

        last = -math.inf
        for i in range(m + 1):
            time = max(real[i] + shift[i], last + 0.05)
            t.times[real[i]] = time
            last = time
            end = real[i + 1] if i < m else e
            for k in range(real[i] + 1, end):
                t.times[k] = time
    for k in keep:  # the user's "leave this frame as it is"
        if 0 < k < n:
            t.times[k] = float(k)
            t.duplicates = [d for d in t.duplicates if d != k]
            t.retimed = [r for r in t.retimed if r != k]
    for k in sorted(repeats):
        if 0 < k < n and k not in keep and k not in t.duplicates:
            t.times[k] = t.times[k - 1]
            t.retimed = [r for r in t.retimed if r != k]
            t.duplicates.append(k)
    for lo, hi in rebuild:
        if 0 <= lo and hi < n and hi - lo > 1 and t.times[hi] > t.times[lo]:
            for k in range(lo + 1, hi):
                t.times[k] = t.times[lo]
                if k in t.retimed:
                    t.retimed.remove(k)
                if k not in t.duplicates:
                    t.duplicates.append(k)
    t.duplicates.sort()
    return t


def solve_times(slots, eqs, pull=0.02):
    """Least-squares offsets x from votes (T[i]-T[i-1]) = r(T[i+1]-T[i-1]), light pull to 0. Conjugate gradient."""
    n = len(slots)

    def J(v):
        return [(r - 1) * v[i - 1] + v[i] - r * v[i + 1] for i, r in eqs]

    def Jt(e):
        out = [0.0] * n
        for k, (i, r) in enumerate(eqs):
            out[i - 1] += (r - 1) * e[k]
            out[i] += e[k]
            out[i + 1] -= r * e[k]
        return out

    def A(v):
        return [p + pull * q for p, q in zip(Jt(J(v)), v)]
    b = [-v for v in Jt(J(slots))]
    x, res, p = [0.0] * n, list(b), list(b)
    rr = sum(v * v for v in res)
    for _ in range(4 * n + 50):
        if rr <= 1e-12:
            break
        ap = A(p)
        alpha = rr / sum(u * v for u, v in zip(p, ap))
        for k in range(n):
            x[k] += alpha * p[k]
            res[k] -= alpha * ap[k]
        rr2 = sum(v * v for v in res)
        p = [res[k] + rr2 / rr * p[k] for k in range(n)]
        rr = rr2
    return x


def cadence_regions(motion, gap, in_hold):
    """Stretches where one step in every 3-6 is clearly longer than both its neighbours, at the same place in the
    cycle every time (a dropped-frame cadence). Each step is compared only with the steps right beside it, so the
    test holds while the movement speeds up, slows down or stops in between. Returns [(lo, hi, period, phase, long)]:
    the long step sits at every gap q with q % period == phase and is `long` short ones (2 = one frame dropped)."""
    m = len(motion)

    def peak(q):  # 1: longer than both neighbours by 35%+; 0: not; None: too little motion, or next to a hold / repeat
        if not (0 < q < m - 1) or in_hold[q - 1] or in_hold[q] or in_hold[q + 1] or gap[q - 1] != 1 or gap[q] != 1 or gap[q + 1] != 1:
            return None
        # Enough motion around here, not in this one step: in slow movement the short steps are the ones to compare with.
        near = [motion[k] for k in range(max(0, q - 4), min(m - 1, q + 4) + 1) if not in_hold[k]]
        if sum(near) / len(near) < 0.06:
            return None
        return 1 if motion[q] > 1.35 * max(motion[q - 1], motion[q + 1]) else 0
    pk = [peak(q) for q in range(m)]
    found = [(0, 0)] * m
    for i in range(m):
        w = [q for q in range(max(0, i - 12), min(m - 1, i + 12) + 1) if pk[q] is not None]
        if len(w) < 12:
            continue
        best = 0.0
        for p in range(3, 7):
            for phase in range(p):
                on = [q for q in w if (q - phase) % p == 0]
                off = [q for q in w if (q - phase) % p != 0]
                if len(on) < 4:
                    continue
                hit = sum(pk[q] for q in on) / len(on)
                miss = sum(pk[q] for q in off) / max(1, len(off))
                if hit >= 0.7 and miss <= 0.15 and hit - miss > best:
                    found[i], best = (p, phase), hit - miss
    out, i = [], 0
    while i < m:
        p, phase = found[i]
        if not p:
            i += 1
            continue
        j = i
        while j + 1 < m and found[j + 1] == (p, phase):
            j += 1

        def beat(a, b):  # one whole period with its long step in place, no other long step and no hold
            return a >= 0 and b < m and all(not in_hold[q] and gap[q] == 1 and (pk[q] == 1) == (q % p == phase) for q in range(a, b + 1))
        # From the first to the last long step really seen, then on for as long as the beat goes on (the window above
        # cannot see it near the ends of a shot). Never across a hold: hold gaps keep their timing.
        parts = [[]]
        for q in range(i, j + 1):
            if in_hold[q]:
                parts.append([])
            else:
                parts[-1].append(q)
        for part in parts:
            start = out[-1][1] + 1 if out else 0  # the stretch before may have run on into this one
            hits = [q for q in part if q >= start and q % p == phase and pk[q] == 1]
            if len(hits) < 3:
                continue
            lo, hi = hits[0], hits[-1]
            while lo - p >= start and beat(lo - p, lo - 1):
                lo -= p
            while beat(hi + 1, hi + p):
                hi += p
            sizes = [2 * motion[q] / max(1e-6, motion[q - 1] + motion[q + 1]) for q in hits]
            a, b = max(start, lo - p + 1), min(m - 1, hi + p - 1)
            a = max([q + 1 for q in range(a, lo + 1) if in_hold[q]] or [a])
            b = min([q - 1 for q in range(hi, b + 1) if in_hold[q]] or [b])
            out.append((a, b, p, phase, min(2.0, median(sizes))))
        i = j + 1
    return out


def even_out(dev, pull, anchor_start, anchor_end):
    """min sum (c[t+1]-c[t]-dev[t])^2 + pull*sum c^2 (+ anchors); tridiagonal, Thomas algorithm."""
    k = len(dev) + 1
    diag, rhs = [pull] * k, [0.0] * k
    if anchor_start:
        diag[0] += 1
    if anchor_end:
        diag[k - 1] += 1
    for t, d in enumerate(dev):
        diag[t] += 1
        diag[t + 1] += 1
        rhs[t] -= d
        rhs[t + 1] += d
    cp, dp = [0.0] * k, [0.0] * k
    cp[0], dp[0] = -1 / diag[0], rhs[0] / diag[0]
    for t in range(1, k):
        den = diag[t] + cp[t - 1]
        cp[t] = -1 / den
        dp[t] = (rhs[t] + dp[t - 1]) / den
    c = [0.0] * k
    c[-1] = dp[-1]
    for t in range(k - 2, -1, -1):
        c[t] = dp[t] - cp[t] * c[t + 1]
    return c


def uneven_frames(t: Timing, section=None):
    """Frames whose timing is off: repeated, broken or mistimed ones, and jumps (one each, not the ~1 s they are
    spread over). section: count only source frames (first, last)."""
    slips = [k for k in t.retimed if not any(abs(c - k) <= 13 for c in t.seams)]
    found = set(t.duplicates) | set(t.glitches) | set(t.seams) | set(slips)
    return len(found if section is None else [k for k in found if section[0] <= k <= section[1]])


def op_source(op):
    """Source position an output frame shows."""
    return float(op[1]) if op[0] == "copy" else op[1] + op[3] * (op[2] - op[1])


def make_plan(timing: Timing, ratio: float):
    """Output frame j shows true time j/ratio. Ops: ("copy", a) or ("mix", a, b, phase)."""
    tau, n = timing.times, len(timing.times)
    out_count = max(1, math.ceil(n * ratio - 1e-6))
    starts, ends = [0] + timing.cuts, timing.cuts + [n]
    snap = 0.04
    ops, shot = [], 0
    for j in range(out_count):
        t = j / ratio
        while shot + 1 < len(starts) and t >= ends[shot] - 0.5:
            shot += 1
        s, e = starts[shot], ends[shot]
        if t <= tau[s]:
            ops.append(("copy", s))
            continue
        if t >= tau[e - 1]:
            ops.append(("copy", e - 1))
            continue
        lo, hi = s, e - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if tau[mid] > t:
                hi = mid
            else:
                lo = mid + 1
        b = lo
        a = b - 1
        while a > s and tau[a - 1] == tau[a]:
            a -= 1
        phase = (t - tau[a]) / (tau[b] - tau[a])
        if phase < snap:
            ops.append(("copy", a))
        elif phase > 1 - snap:
            ops.append(("copy", b))
        else:
            ops.append(("mix", a, b, phase))
    return ops


def self_test():
    """Same checks as the macOS app's selftest (timing part). Run: python -m truecadence.timing"""
    from types import SimpleNamespace as NS

    def clip(steps, hist=None, res=0.2, dmul=3):
        return NS(count=len(steps) + 1, step=[0] + steps, diff=[0] + [s * dmul for s in steps],
                  residual=[0] + [res] * len(steps), hist_dist=[0] + (hist or [0.01] * len(steps)),
                  ratio=[], brightness=[], ncc=[], skip_diff=[])
    # 16 fps padded to 24 by repeats -> 16 duplicates, even times.
    n = 48
    pos = [2 * ((2 * i) // 3) for i in range(n)]
    t = compute_timing(clip([pos[i] - pos[i - 1] for i in range(1, n)]))
    assert not t.cuts and len(t.duplicates) == 16, (t.cuts, len(t.duplicates))
    real = [i for i in range(n - 3) if i == 0 or pos[i] != pos[i - 1]]
    off = sum(t.times[i] - pos[i] * 0.75 for i in real) / len(real)
    assert all(abs(t.times[i] - (pos[i] * 0.75 + off)) < 0.1 for i in real)
    # Real speed changes, stop, hold, reverse: untouched.
    r = [3, 3, 3, 3, 2.5, 2, 1.5, 1, 0.5, 0, 0, 0, 0, 0.5, 1, 2, 3, 4, 5, 5, 5, 5]
    tb = compute_timing(clip(r))
    assert tb.times == [float(i) for i in range(len(r) + 1)] and not tb.retimed and not tb.duplicates and len(tb.holds) == 1
    # Burst spread; lasting speed-up left alone.
    burst = [6.0 if i == 20 else 3.0 for i in range(40)]
    tbu = compute_timing(clip(burst))
    gaps = [tbu.times[i] - tbu.times[i - 1] for i in range(1, 41)]
    assert gaps[20] > 1.6 and abs(tbu.times[0]) < 0.06 and abs(tbu.times[40] - 40) < 0.06
    content = [sum(burst[:k]) for k in range(41)]
    assert max((content[i] - content[i - 1]) / gaps[i - 1] for i in range(1, 41)) < 1.3 * 3
    assert not compute_timing(clip([6.0 if i >= 20 else 3.0 for i in range(40)])).retimed
    # 30 fps cut to 24 (steps 3,3,3,6 over and over): frames land on their content time, speed even, ends in place.
    drop = [6.0 if i % 4 == 3 else 3.0 for i in range(60)]
    tcd = compute_timing(clip(drop))
    cpos = [sum(drop[:k]) for k in range(61)]
    cspeed = [(cpos[k] - cpos[k - 1]) / (tcd.times[k] - tcd.times[k - 1]) for k in range(13, 48)]
    assert max(cspeed) / min(cspeed) < 1.25 and all(abs(tcd.times[k] - k) < 0.8 for k in range(61)), cspeed
    # The same rhythm in slow movement, where the short steps are under 0.1 px, is found too.
    sc = clip([s * 0.027 for s in drop])
    sc.diff = [0.6 + s * 4 for s in sc.step]
    ts = compute_timing(sc)
    sspeed = [(cpos[k] - cpos[k - 1]) / (ts.times[k] - ts.times[k - 1]) for k in range(13, 48)]
    assert max(sspeed) / min(sspeed) < 1.25, sspeed
    # One stray huge reading inside the rhythm must not drag the frames around it along.
    stray = compute_timing(clip([90.0 if i == 30 else v for i, v in enumerate(drop)])).times
    assert all(abs(stray[k] - k) < 1 for k in range(61)), stray
    # The beat changes place halfway: two stretches side by side, still in order and within a frame.
    for at in range(24, 41):
        tt = compute_timing(clip([6.0 if i % 4 == (3 if i < at else 1) else 3.0 for i in range(72)])).times
        assert all(abs(tt[k] - k) < 1 and (k == 0 or tt[k] > tt[k - 1]) for k in range(73)), (at, tt)
    # Hard cut found; dissolve is no cut.
    c = clip([3] * len(r))
    c.diff = [0] + [9] * len(r)
    c.diff[10], c.hist_dist[10] = 60, 0.8
    assert compute_timing(c).cuts == [10]
    c.diff = [0] + [12] * len(r)
    for k in range(6, 16):
        c.hist_dist[k] = 0.5
    tc = compute_timing(c)
    assert not tc.cuts and tc.times == [float(i) for i in range(len(r) + 1)]
    # Plans.
    assert make_plan(Timing([0., 1., 2., 3.]), 2) == [("copy", 0), ("mix", 0, 1, 0.5), ("copy", 1), ("mix", 1, 2, 0.5),
                                                       ("copy", 2), ("mix", 2, 3, 0.5), ("copy", 3), ("copy", 3)]
    assert len(make_plan(Timing([float(i) for i in range(158)]), 1.25)) == 198
    assert len(make_plan(Timing([float(i) for i in range(144)]), 25 / 24)) == 150
    assert ("mix", 1, 2, 0.5) not in make_plan(Timing([0., 1., 2., 3.], cuts=[2]), 2)
    # Per-point votes: one frame 0.4 late is moved, the rest stay.
    n = 40
    ct = [20.4 if i == 20 else float(i) for i in range(n)]
    v = clip([3 * (ct[i] - ct[i - 1]) for i in range(1, n)])
    v.diff = [0] + [9 * (ct[i] - ct[i - 1]) for i in range(1, n)]
    v.ratio = [math.nan] + [(ct[i] - ct[i - 1]) / (ct[i + 1] - ct[i - 1]) for i in range(1, n - 1)] + [math.nan]
    tv = compute_timing(v)
    assert abs(tv.times[20] - 20.4) < 0.1 and all(i == 20 or abs(tv.times[i] - i) < 0.1 for i in range(n))
    assert compute_timing(v, keep=[20]).times[20] == 20.0 and 20 not in compute_timing(v, keep=[20]).retimed
    m = compute_timing(v, cuts=[20], repeats=[30])
    assert 20 in m.cuts and 30 in m.duplicates and m.times[30] == m.times[29], "marks by hand ignored"
    assert compute_timing(c, no_cuts=[10]).cuts == []
    rb = compute_timing(v, rebuild=[(10, 15)])  # in/out kept, 11-14 made new between them
    plan = make_plan(rb, 1.0)
    assert all(k in rb.duplicates for k in range(11, 15)) and not any(op[0] == "copy" and 11 <= op[1] <= 14 for op in plan)
    print("timing self-test ok")


if __name__ == "__main__":
    self_test()
