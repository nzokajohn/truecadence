"""Makes docs/pingpong_original.mp4: python docs/make_pingpong.py out.mp4
Ping-pong demo source: ball hops bar to bar, left to right and back (8 s loop).
Filmed badly: motion sampled at 16 fps, padded to 24 fps with repeated frames, plus two hiccups."""
import subprocess, sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from truecadence.models import ffmpeg_paths  # noqa: E402
W, H, FPS, DUR = 960, 540, 24, 8.0
heights = [150, 230, 120, 270, 180, 250, 140, 210]
n = len(heights); bw = 70; gap = (W - 80 - n * bw) / (n - 1)
xs = [40 + i * (bw + gap) + bw / 2 for i in range(n)]
tops = [H - 60 - h for h in heights]
R = 22
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)

def ball(t):
    """Continuous position at time t (s). 14 hops per loop: 0->7 and back."""
    hops = 2 * (n - 1); u = (t % DUR) / DUR * hops
    k = int(u); f = u - k
    a = k if k < n - 1 else hops - k; b = a + 1 if k < n - 1 else a - 1
    x = xs[a] + (xs[b] - xs[a]) * f
    y0, y1 = tops[a] - R, tops[b] - R
    y = y0 + (y1 - y0) * f - 120 * 4 * f * (1 - f)  # parabola arc
    return x, y

base = np.zeros((H, W, 3), np.float32); base[:] = (0.07, 0.08, 0.10)
base[H - 60:, :] = (0.13, 0.14, 0.17)
for x, top in zip(xs, tops):
    base[int(top):H - 60, int(x - bw / 2):int(x + bw / 2)] = (0.25, 0.55, 0.95)
    base[int(top):int(top) + 6, int(x - bw / 2):int(x + bw / 2)] = (0.55, 0.78, 1.0)

def frame(t):
    x, y = ball(t)
    d = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
    a = np.clip(R + 0.5 - d, 0, 1)[..., None]
    img = base * (1 - a) + np.array([1.0, 0.62, 0.15], np.float32) * a
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)

frames = int(DUR * FPS)
times = [int(i * 16 / 24) / 16 for i in range(frames)]   # 16 fps motion padded to 24
times[70] = times[69]; times[150] = times[149]           # two extra hiccups (frozen frame)
out = sys.argv[1]
p = subprocess.Popen([ffmpeg_paths()[0], "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                      "-i", "-", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)
for t in times:
    p.stdin.write(frame(t).tobytes())
p.stdin.close(); p.wait()
