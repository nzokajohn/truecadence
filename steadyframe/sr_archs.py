"""Inference-only RealPLKSR (DeH264 clean-up) and SPAN (2x/4x upscale), laid out to load the published weights.
Input/output: RGB 0-1, (1, 3, H, W)."""
import torch
import torch.nn as nn
import torch.nn.functional as F


# ---- RealPLKSR -------------------------------------------------------------------------------------------
class DCCM(nn.Sequential):
    def __init__(self, dim):
        super().__init__(nn.Conv2d(dim, dim * 2, 3, 1, 1), nn.Mish(), nn.Conv2d(dim * 2, dim, 3, 1, 1))


class PLKConv(nn.Module):
    """Large kernel on the first `idx` channels only."""

    def __init__(self, idx, kernel):
        super().__init__()
        self.idx = idx
        self.conv = nn.Conv2d(idx, idx, kernel, 1, kernel // 2)

    def forward(self, x):
        return torch.cat((self.conv(x[:, :self.idx].contiguous()), x[:, self.idx:]), 1)


class EA(nn.Module):
    def __init__(self, dim):
        super().__init__()
        self.f = nn.Sequential(nn.Conv2d(dim, dim, 3, 1, 1), nn.Sigmoid())

    def forward(self, x):
        return x * self.f(x)


class PLKBlock(nn.Module):
    def __init__(self, dim, idx, kernel, groups):
        super().__init__()
        self.channel_mixer = DCCM(dim)
        self.lk = PLKConv(idx, kernel)
        self.attn = EA(dim)
        self.refine = nn.Conv2d(dim, dim, 1)
        self.norm = nn.GroupNorm(groups, dim)

    def forward(self, x):
        return self.norm(self.refine(self.attn(self.lk(self.channel_mixer(x))))) + x


class RealPLKSR(nn.Module):
    def __init__(self, dim=64, blocks=28, idx=16, kernel=17, groups=4, scale=1):
        super().__init__()
        self.scale = scale
        self.feats = nn.Sequential(nn.Conv2d(3, dim, 3, 1, 1), *[PLKBlock(dim, idx, kernel, groups) for _ in range(blocks)],
                                   nn.Identity(), nn.Conv2d(dim, 3 * scale * scale, 3, 1, 1))  # index 29 = dropout

    def forward(self, x):
        y = self.feats(x) + torch.repeat_interleave(x, self.scale * self.scale, 1)
        return F.pixel_shuffle(y, self.scale) if self.scale > 1 else y


# ---- SPAN ------------------------------------------------------------------------------------------------
class Conv3XC(nn.Module):
    """Training-time 1x1-3x3-1x1 + skip, fused into one 3x3 conv (eval_conv) for inference."""

    def __init__(self, cin, cout, gain=2):
        super().__init__()
        self.sk = nn.Conv2d(cin, cout, 1)
        self.conv = nn.Sequential(nn.Conv2d(cin, cin * gain, 1), nn.Conv2d(cin * gain, cout * gain, 3),
                                  nn.Conv2d(cout * gain, cout, 1))
        self.eval_conv = nn.Conv2d(cin, cout, 3, 1, 1)

    def fuse(self):
        w1, b1 = self.conv[0].weight, self.conv[0].bias
        w2, b2 = self.conv[1].weight, self.conv[1].bias
        w3, b3 = self.conv[2].weight, self.conv[2].bias
        w = F.conv2d(w1.flip(2, 3).permute(1, 0, 2, 3), w2, padding=2).flip(2, 3).permute(1, 0, 2, 3)
        b = (w2 * b1.reshape(1, -1, 1, 1)).sum((1, 2, 3)) + b2
        w = F.conv2d(w.flip(2, 3).permute(1, 0, 2, 3), w3).flip(2, 3).permute(1, 0, 2, 3)
        b = (w3 * b.reshape(1, -1, 1, 1)).sum((1, 2, 3)) + b3
        w = w + F.pad(self.sk.weight, (1, 1, 1, 1))
        return w, b + self.sk.bias

    def forward(self, x):
        return self.eval_conv(x)  # load_span refreshes these from the training branches (stored copies are stale)


class SPAB(nn.Module):
    def __init__(self, c):
        super().__init__()
        self.c1_r, self.c2_r, self.c3_r = Conv3XC(c, c), Conv3XC(c, c), Conv3XC(c, c)

    def forward(self, x):
        o1 = F.silu(self.c1_r(x))  # reference code's in-place SiLU: the returned branch is activated too
        o3 = self.c3_r(F.silu(self.c2_r(o1)))
        return (o3 + x) * (torch.sigmoid(o3) - 0.5), o1


class SPAN(nn.Module):
    def __init__(self, scale, c=48):
        super().__init__()
        self.register_buffer("mean", torch.tensor([0.4488, 0.4371, 0.4040]).view(1, 3, 1, 1))
        self.conv_1 = Conv3XC(3, c)
        for i in range(1, 7):
            setattr(self, f"block_{i}", SPAB(c))
        self.conv_cat = nn.Conv2d(c * 4, c, 1)
        self.conv_2 = Conv3XC(c, c)
        self.upsampler = nn.Sequential(nn.Conv2d(c, 3 * scale * scale, 3, 1, 1), nn.PixelShuffle(scale))

    def forward(self, x):
        f = self.conv_1((x - self.mean) * 255.0)
        b1, _ = self.block_1(f)
        b = b1
        for i in range(2, 6):
            b, _ = getattr(self, f"block_{i}")(b)
        b6, b5_2 = self.block_6(b)
        return self.upsampler(self.conv_cat(torch.cat((f, self.conv_2(b6), b1, b5_2), 1)))


def load_plksr(path):
    from . import safetensors_load
    net = RealPLKSR()
    net.load_state_dict(safetensors_load.load(path), strict=True)
    return net.eval()


def load_span(path, scale):
    from . import safetensors_load
    net = SPAN(scale)
    net.load_state_dict(safetensors_load.load(path), strict=False)  # 'mean' is ours
    with torch.no_grad():
        for m in net.modules():
            if isinstance(m, Conv3XC):
                m.eval_conv.weight[:], m.eval_conv.bias[:] = m.fuse()
    return net.eval()


# ---- RealPLKSR + DySample (Nomos2) -----------------------------------------------------------------------
class DySample(nn.Module):
    """Learned point-sampling upsampler (Liu et al. 2023): predicts per-pixel sample offsets, then grid_sample."""

    def __init__(self, cin, cout, scale, groups=4):
        super().__init__()
        self.scale, self.groups = scale, groups
        self.end_conv = nn.Conv2d(cin, cout, 1)
        self.offset = nn.Conv2d(cin, 2 * groups * scale * scale, 1)
        self.scope = nn.Conv2d(cin, 2 * groups * scale * scale, 1, bias=False)
        self.register_buffer("init_pos", torch.zeros(1, 2 * groups * scale * scale, 1, 1))  # loaded from weights
        self.base = None  # fixed pixel-centre grid for a fixed input size (Core ML export)

    @staticmethod
    def grid(H, W):
        ch, cw = torch.arange(H) + 0.5, torch.arange(W) + 0.5
        return torch.stack(torch.meshgrid([cw, ch], indexing="ij")).transpose(1, 2).unsqueeze(1).unsqueeze(0).float()

    def forward(self, x):
        s = self.scale
        offset = self.offset(x) * self.scope(x).sigmoid() * 0.5 + self.init_pos
        B, _, H, W = offset.shape
        offset = offset.view(B, 2, -1, H, W)
        coords = (self.base if self.base is not None else self.grid(H, W)).to(x.device)
        coords = 2 * (coords + offset) / torch.tensor([W, H], dtype=x.dtype, device=x.device).view(1, 2, 1, 1, 1) - 1
        coords = F.pixel_shuffle(coords.reshape(B, -1, H, W), s).view(B, 2, -1, s * H, s * W)
        coords = coords.permute(0, 2, 3, 4, 1).contiguous().flatten(0, 1)
        # Clamp to the outer pixel centres = border padding (MPS has no "border" mode).
        lim = torch.tensor([1 - 1 / W, 1 - 1 / H], dtype=x.dtype, device=x.device)
        coords = torch.maximum(torch.minimum(coords, lim), -lim)
        out = F.grid_sample(x.reshape(B * self.groups, -1, H, W), coords, mode="bilinear",
                            align_corners=False, padding_mode="zeros").view(B, -1, s * H, s * W)
        return self.end_conv(out)


class RealPLKSRDySample(RealPLKSR):
    def __init__(self, scale=4):
        super().__init__(scale=scale)
        self.to_img = DySample(3 * scale * scale, 3, scale)

    def forward(self, x):
        return self.to_img(self.feats(x) + torch.repeat_interleave(x, self.scale * self.scale, 1))


def load_nomos2(path, scale=4, tile=None):
    sd = torch.load(path, map_location="cpu", weights_only=True)  # weights only: no pickled code runs
    sd = sd.get("params_ema", sd.get("params", sd))
    net = RealPLKSRDySample(scale)
    net.load_state_dict(sd, strict=True)
    if tile:
        net.to_img.base = DySample.grid(tile, tile)
    return net.eval()
