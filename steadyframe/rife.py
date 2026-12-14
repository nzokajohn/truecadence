"""RIFE v4.25/4.26/4.25-lite (Practical-RIFE, MIT, hzwer) flow network, written for Core ML export.
Matches the official train_log/IFNet_HDv3.py (inference-only parts, no teacher/caltime).
Differences from the reference code, both exact: 1/k bilinear downscales are done by slicing (Core ML can't take
float output sizes), and warping takes a precomputed normalized grid + per-axis pixel scale as inputs."""
import torch
import torch.nn as nn
import torch.nn.functional as F

SCALES = [16, 8, 4, 2, 1]
LITE_SCALES = [32, 16, 8, 4, 1]  # 4.25-lite: block4 width 24, input multiple of 128


def conv(cin, cout, k=3, s=1, p=1):
    return nn.Sequential(nn.Conv2d(cin, cout, k, s, p), nn.LeakyReLU(0.2, True))


def down(x, k):
    """Bilinear 1/k downscale, align_corners=False: mean of the two centre pixels per k-block (k even)."""
    if k == 1:
        return x
    x = (x[:, :, k // 2 - 1::k, :] + x[:, :, k // 2::k, :]) * 0.5
    return (x[:, :, :, k // 2 - 1::k] + x[:, :, :, k // 2::k]) * 0.5


def warp(img, flow, grid, scale):
    g = (grid + flow * scale).permute(0, 2, 3, 1).clamp(-1, 1)  # clamp = border padding (MPS lacks "border")
    return F.grid_sample(img, g, mode="bilinear", padding_mode="zeros", align_corners=True)


class Head(nn.Module):
    def __init__(self):
        super().__init__()
        self.cnn0 = nn.Conv2d(3, 16, 3, 2, 1)
        self.cnn1 = nn.Conv2d(16, 16, 3, 1, 1)
        self.cnn2 = nn.Conv2d(16, 16, 3, 1, 1)
        self.cnn3 = nn.ConvTranspose2d(16, 4, 4, 2, 1)
        self.relu = nn.LeakyReLU(0.2, True)

    def forward(self, x):
        x = self.relu(self.cnn0(x))
        x = self.relu(self.cnn1(x))
        x = self.relu(self.cnn2(x))
        return self.cnn3(x)


class ResConv(nn.Module):
    def __init__(self, c):
        super().__init__()
        self.conv = nn.Conv2d(c, c, 3, 1, 1)
        self.beta = nn.Parameter(torch.ones((1, c, 1, 1)))
        self.relu = nn.LeakyReLU(0.2, True)

    def forward(self, x):
        return self.relu(self.conv(x) * self.beta + x)


class IFBlock(nn.Module):
    def __init__(self, cin, c):
        super().__init__()
        self.conv0 = nn.Sequential(conv(cin, c // 2, 3, 2, 1), conv(c // 2, c, 3, 2, 1))
        self.convblock = nn.Sequential(*[ResConv(c) for _ in range(8)])
        self.lastconv = nn.Sequential(nn.ConvTranspose2d(c, 4 * 13, 4, 2, 1), nn.PixelShuffle(2))

    def forward(self, x, flow, scale):
        x = down(x, scale)
        if flow is not None:
            x = torch.cat((x, down(flow, scale) / scale), 1)
        tmp = self.lastconv(self.convblock(self.conv0(x)))
        if scale != 1:
            tmp = F.interpolate(tmp, scale_factor=scale, mode="bilinear", align_corners=False)
        return tmp[:, :4] * scale, tmp[:, 4:5], tmp[:, 5:]


class IFNet425(nn.Module):
    """forward -> (flow: img0 dx,dy, img1 dx,dy in pixels; mask after sigmoid).
    Input size: multiple of 4 * scales[0] (64, or 128 for lite)."""

    def __init__(self, lite=False):
        super().__init__()
        self.scales = LITE_SCALES if lite else SCALES
        self.block0 = IFBlock(7 + 8, 192)
        self.block1 = IFBlock(8 + 4 + 8 + 8, 128)
        self.block2 = IFBlock(8 + 4 + 8 + 8, 96)
        self.block3 = IFBlock(8 + 4 + 8 + 8, 64)
        self.block4 = IFBlock(8 + 4 + 8 + 8, 24 if lite else 32)
        self.encode = Head()

    def forward(self, img0, img1, timestep, grid, scale):
        f0, f1 = self.encode(img0), self.encode(img1)
        blocks = [self.block0, self.block1, self.block2, self.block3, self.block4]
        flow = mask = feat = None
        w0, w1 = img0, img1
        for i, blk in enumerate(blocks):
            if flow is None:
                flow, mask, feat = blk(torch.cat((img0, img1, f0, f1, timestep), 1), None, self.scales[i])
            else:
                wf0, wf1 = warp(f0, flow[:, :2], grid, scale), warp(f1, flow[:, 2:4], grid, scale)
                fd, mask, feat = blk(torch.cat((w0, w1, wf0, wf1, timestep, mask, feat), 1), flow, self.scales[i])
                flow = flow + fd
            w0, w1 = warp(img0, flow[:, :2], grid, scale), warp(img1, flow[:, 2:4], grid, scale)
        return flow, torch.sigmoid(mask)


def load(path, lite=False):
    net = IFNet425(lite)
    sd = torch.load(path, map_location="cpu", weights_only=True)  # weights only: no pickled code runs
    sd = {k.removeprefix("module."): v for k, v in sd.items()
          if not k.startswith(("module.teacher", "module.caltime"))}
    net.load_state_dict(sd, strict=True)
    return net.eval()
