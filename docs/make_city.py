"""Makes docs/city_24fps.mp4: python docs/make_city.py out.mp4 [fps]
24 -> 240 fps demo source: a camera move past a city with a bouncing ball, 4 s, every frame at its exact time."""
import subprocess, sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from truecadence.models import ffmpeg_paths  # noqa: E402
W, H, DUR, SS = 960, 540, 4, 4            # SS: layers are drawn 4x wide, so they move in fractions of a pixel
FPS = int(sys.argv[2]) if len(sys.argv) > 2 else 24
GROUND = H - 90
rng = np.random.default_rng(4)
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
v = (yy / H)[..., None]
sky = np.array([0.09, 0.11, 0.24], np.float32) * (1 - v) + np.array([0.95, 0.50, 0.38], np.float32) * v
d = np.hypot(xx - 700, yy - 210)
sky += np.clip(62 - d, 0, 1)[..., None] * (np.array([1.0, 0.86, 0.62]) - sky)


def city(speed, lo, hi, wide, colour, window):
    """One layer that repeats after exactly DUR seconds: colour and coverage."""
    n = speed * DUR * SS
    c, a = np.zeros((H, n, 3), np.float32), np.zeros((H, n, 1), np.float32)
    x = 0
    while x < n:
        w = min(n - x, int(rng.integers(*wide)) * SS)
        if n - x - w < wide[0] * SS:
            w = n - x
        top = GROUND - int(rng.integers(lo, hi))
        c[top:, x:x + w] = np.array(colour) * rng.uniform(0.85, 1.15)
        a[top:, x:x + w] = 1
        for wy in range(top + 12, GROUND - 14, 20):
            for wx in range(x + 10 * SS, x + w - 14 * SS, 18 * SS):
                if rng.random() < 0.6:
                    c[wy:wy + 10, wx:wx + 8 * SS] = window
        x += w
    return speed, c, a


layers = [city(60, 130, 260, (50, 90), (0.27, 0.20, 0.36), (0.62, 0.42, 0.45)),
          city(180, 60, 190, (70, 130), (0.12, 0.12, 0.24), (1.0, 0.78, 0.42))]
n = 480 * DUR * SS
road = np.zeros((H - GROUND, n, 3), np.float32) + np.array([0.10, 0.11, 0.17], np.float32)
road[:5] = (0.35, 0.36, 0.48)
road[44:52, (np.arange(n) // SS) % 160 < 80] = (0.85, 0.80, 0.62)


def shifted(layer, px):
    i = (int(round(px * SS)) + np.arange(W * SS)) % layer.shape[1]
    return layer[:, i].reshape(layer.shape[0], W, SS, -1).mean(2)


def frame(t):
    img = sky.copy()
    for speed, c, a in layers:
        k = shifted(a, speed * t)
        img = img * (1 - k) + shifted(c * a, speed * t)
    img[GROUND:] = shifted(road, 480 * t)
    u = (t * 1.5) % 1                                     # 1.5 bounces a second
    r, x, y = 34, 330 + 90 * np.sin(2 * np.pi * t / DUR), GROUND - 34 - 250 * 4 * u * (1 - u)
    e = np.hypot(xx - x, yy - y)
    img += np.clip(r + 0.5 - e, 0, 1)[..., None] * (np.array([1.0, 0.60, 0.14], np.float32) - img)
    spin = np.cos(np.arctan2(yy - y, xx - x) - 2.5 * t) * e   # a stripe that turns with the ball
    img += (np.clip(r - 1 - e, 0, 1) * np.clip(5.5 - np.abs(spin), 0, 1))[..., None] * (np.array([1.0, 0.93, 0.80], np.float32) - img)
    return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


if __name__ == "__main__":
    p = subprocess.Popen([ffmpeg_paths()[0], "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                          "-i", "-", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", sys.argv[1]], stdin=subprocess.PIPE)
    for i in range(DUR * FPS):
        p.stdin.write(frame(i / FPS).tobytes())
    p.stdin.close(); p.wait()
