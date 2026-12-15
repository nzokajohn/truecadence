"""Separate moving subjects: where a fast ball passes lit windows, the new frame must come closer to the exact picture.
python tests/layers_test.py   (needs the RIFE model)"""
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "docs"))
sys.argv = sys.argv[:1]  # make_city reads its own
from make_city import frame  # noqa: E402

from truecadence.layers import Layers  # noqa: E402
from truecadence.render import Interpolator, device  # noqa: E402

dev = device()


def at(t):
    return torch.from_numpy(frame(t / 24).copy()).permute(2, 0, 1).float().to(dev) / 255


def wrong(x, truth, r=2):
    """Pixels with nothing like them within r pixels of the same spot in the exact picture."""
    best = torch.full(x.shape[1:], 9.0, device=dev)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            best = torch.minimum(best, (x - truth.roll((dy, dx), (1, 2))).abs().amax(0))
    return int((best > 0.1).sum())


rife = Interpolator(dev)
layers = Layers(rife)
names = list(range(14, 20))  # the ball hits the ground at 16, the hardest spot
frames, steps = [at(n) for n in names], [n - 16.0 for n in names]
plain = rife(frames[2], frames[3], 0.5)
new = layers(plain.clone(), frames, steps, 2, names, 0.5)
a, b = wrong(plain, at(16.5)), wrong(new, at(16.5))
print(f"wrong pixels: {a} without, {b} with layers")
assert layers.used == 1 and b < 0.7 * a
still = [frames[0]] * 6  # nothing moves: nothing may change
assert torch.equal(Layers(rife)(plain.clone(), still, steps, 2, names, 0.5), plain)
print("layers test ok")
