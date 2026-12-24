"""Probe, decode and encode through ffmpeg. Frames are planar float32 G, B, R (ffmpeg gbrpf32le), 0-1 in the
source's own transfer curve (SDR, HLG or PQ values pass through untouched)."""
import json
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from .models import ffmpeg_paths

FFMPEG, FFPROBE = None, None


def tools():
    global FFMPEG, FFPROBE
    if FFMPEG is None:
        FFMPEG, FFPROBE = ffmpeg_paths()
    return FFMPEG, FFPROBE


_NOWINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flashes on Windows


def run(args) -> bytes:
    p = subprocess.run(args, capture_output=True, creationflags=_NOWINDOW)
    if p.returncode != 0:
        raise RuntimeError(f"{Path(args[0]).name} failed: {p.stderr.decode(errors='replace')[-800:]}")
    return p.stdout


def parse_rate(s):
    try:
        a, _, b = (s or "").partition("/")
        v = float(a) / float(b) if b else float(a)
        return v if v > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


@dataclass
class ClipInfo:
    path: Path
    width: int
    height: int
    fps: float
    fps_rational: str
    frames: int
    duration: float
    audio_codec: str | None
    matrix: str            # bt709 / bt601 / bt2020 (YUV<->RGB, same both ways so values round-trip)
    range: str             # tv / pc
    bit_depth: int
    color_tags: list = field(default_factory=list)
    color_label: str = ""
    variable: bool = False  # variable frame rate: read onto a steady `fps` clock by its time stamps

    def inputs(self):
        return sequence_input(self.path, self.fps)


def sequence_input(path, fps):
    """ffmpeg input for a file, or for a folder of numbered frames (an image sequence this program wrote)."""
    path = Path(path)
    if not path.is_dir():
        return ["-i", str(path)]
    f = min(p for p in path.iterdir() if p.suffix in (".png", ".exr"))
    name = f.name.replace("%", "%%")
    return ["-framerate", str(fps), "-start_number", "1", "-i", str(path.as_posix()).replace("%", "%%") + "/" + name[:-8] + "%04d" + f.suffix]


STANDARD_RATES = [(24000 / 1001, "24000/1001"), (24, "24"), (25, "25"), (30000 / 1001, "30000/1001"), (30, "30"),
                  (48, "48"), (50, "50"), (60000 / 1001, "60000/1001"), (60, "60"), (90, "90"), (100, "100"),
                  (120000 / 1001, "120000/1001"), (120, "120"), (240, "240")]


def variable_rate(times):
    """(fps, rational) of the steady clock for frame times (s) that aren't evenly spaced, or None if they are.
    The clock is the usual frame spacing, or the shortest one when a good share of the clip runs faster."""
    t = sorted(set(times))
    d = [b - a for a, b in zip(t, t[1:])][:-1]  # the last frame's spacing is often odd
    if len(d) < 8:
        return None
    s = sorted(d)
    mid, fast = s[len(s) // 2], s[len(s) // 10]
    if mid <= 0 or sum(abs(v - mid) > 0.25 * mid for v in d) == 0:
        return None
    step = fast if 0 < fast < 0.6 * mid else mid
    near = [v for v in d if abs(v - step) <= 0.25 * step]
    fps = min(240.0, len(near) / sum(near))
    best = min(STANDARD_RATES, key=lambda r: abs(r[0] - fps))
    return best if abs(best[0] - fps) < 0.03 * fps else (round(fps, 3), str(round(fps, 3)))


def frame_filter(info, chain):
    return f"fps={info.fps_rational},{chain}" if info.variable else chain


def probe(path, fps=24.0) -> ClipInfo:
    """fps: the rate of an image sequence (a folder), which carries none."""
    path = Path(path)
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix in (".png", ".exr"))
        return replace(probe(files[0]), path=path, fps=fps, fps_rational=str(fps), frames=len(files), duration=len(files) / fps)
    _, ffprobe = tools()
    j = json.loads(run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))
    streams = j.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v or "width" not in v:
        raise RuntimeError(f"No video stream found in {path.name}.")
    # Phone clips shot upright are stored sideways with a rotate flag; ffmpeg turns frames upright on decode.
    rot = next((d.get("rotation") for d in v.get("side_data_list", []) if "rotation" in d), None)
    if rot is None:
        rot = float((v.get("tags") or {}).get("rotate", 0) or 0)
    sideways = round(abs(float(rot))) % 180 == 90
    w, h = (v["height"], v["width"]) if sideways else (v["width"], v["height"])
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = j.get("format", {})
    fps, rational = 24.0, "24"
    for key in ("avg_frame_rate", "r_frame_rate"):  # r_frame_rate is sometimes a timebase (90000/1)
        f = parse_rate(v.get(key))
        if f and f < 241:
            fps, rational = f, v[key]
            break
    duration = float(v.get("duration") or fmt.get("duration") or 0)
    frames = int(v.get("nb_frames") or 0) or round(duration * fps)
    # Phones and screen recorders space frames unevenly. Average and nominal rate then differ; only then is every
    # time stamp read (a pass over the file, no decoding).
    variable = False
    avg, nominal = parse_rate(v.get("avg_frame_rate")), parse_rate(v.get("r_frame_rate"))
    if avg and nominal and abs(avg - nominal) > 0.0005 * nominal:
        out = run([ffprobe, "-v", "error", "-select_streams", f"{v['index']}", "-show_entries", "packet=pts_time",
                   "-of", "csv=p=0", str(path)]).decode()
        stamps = [float(x.strip(",")) for x in out.split() if x.strip(",") not in ("", "N/A")]
        if rate := variable_rate(stamps):
            fps, rational = rate
            variable, frames = True, round((max(stamps) - min(stamps)) * fps) + 1

    def tag(k):
        x = v.get(k)
        return None if x in (None, "", "unknown") else x
    raw_space, prim, trc = tag("color_space"), tag("color_primaries"), tag("color_transfer")
    # The output is YUV: keep the source's matrix tag only if it is a YUV one ("gbr" = RGB source, e.g. ProRes 4444
    # or a screen recording, is not; encoders refuse it). Others get the standard tag for their matrix below.
    space = raw_space if raw_space in ("bt709", "bt470bg", "smpte170m", "bt2020nc", "bt2020c", "smpte240m") else None
    rgb_source = raw_space == "gbr"
    matrix = ("bt2020" if space in ("bt2020nc", "bt2020c") else "bt601" if space in ("bt470bg", "smpte170m")
              else ("bt601" if h < 600 and not rgb_source else "bt709") if space is None else "bt709")
    rng = "pc" if tag("color_range") == "pc" and not rgb_source else "tv"  # RGB is full range by nature; video out is not
    pix = v.get("pix_fmt", "")
    depth = int(v.get("bits_per_raw_sample") or 0) or (16 if "16" in pix else 12 if "12" in pix else 10 if "10" in pix else 8)
    d = {"bt601": ("smpte170m",) * 3, "bt2020": ("bt2020", "bt709", "bt2020nc")}.get(matrix, ("bt709",) * 3)
    tags = ["-color_primaries", prim or d[0], "-color_trc", trc or d[1], "-colorspace", space or d[2], "-color_range", rng]
    names = {"bt709": "Rec.709", "bt2020": "Rec.2020", "smpte170m": "Rec.601", "bt470bg": "Rec.601", "smpte432": "Display P3"}
    curve = {"smpte2084": " PQ (HDR)", "arib-std-b67": " HLG (HDR)"}.get(trc or "", "")
    label = f"{names.get(prim or d[0], prim or d[0])}{curve} · {depth}-bit"
    return ClipInfo(path, w, h, fps, rational, max(frames, 1), duration, audio and audio.get("codec_name"),
                    matrix, rng, depth, tags, label + (" · variable frame rate" if variable else ""), variable)


class Reader:
    """Raw frames from ffmpeg, one at a time."""

    def __init__(self, args, frame_bytes):
        ffmpeg, _ = tools()
        self.n = frame_bytes
        self.p = subprocess.Popen([ffmpeg, "-v", "error"] + args + ["-f", "rawvideo", "-"], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=_NOWINDOW)

    def read(self):
        b = self.p.stdout.read(self.n)
        return b if b and len(b) == self.n else None

    def close(self):
        try:
            self.p.stdout.close()
        finally:
            self.p.kill()
            self.p.wait()


def gray_frames(info: ClipInfo, w: int, h: int, every=1) -> Reader:
    return Reader([*info.inputs(), "-an", "-sn", "-fps_mode", "passthrough",
                   "-vf", frame_filter(info, (f"select='not(mod(n\\,{every}))'," if every > 1 else "") + f"scale={w}:{h}:flags=area,format=gray")], w * h)


def float_frames(info: ClipInfo, start=0) -> Reader:
    """start: first source frame to hand over (earlier ones are decoded but never converted or sent)."""
    vf = (f"trim=start_frame={start}," if start else "") + f"scale=in_color_matrix={info.matrix}:in_range={info.range},format=gbrpf32le"
    return Reader([*info.inputs(), "-an", "-sn", "-fps_mode", "passthrough", "-vf", frame_filter(info, vf)],
                  3 * info.width * info.height * 4)


def viewer_frames(info: ClipInfo, i: int, w: int, h: int, rate: float, result=None, count=None) -> Reader:
    """8-bit RGB pictures for the viewer from source frame i on, at `rate` per second of the finished file. result: a render
    of this clip (see render.Result): each picture then has the original on top and the result, at the same moment, below."""
    speed = result.speed if result else 1.0

    def shape(chain):
        return f"{chain}setpts=(PTS-STARTPTS),fps={rate:.6f},scale={w}:{h},setsar=1,format=rgb24"
    if info.variable:  # its clock comes from the time stamps: count from the start
        args, first = info.inputs(), frame_filter(info, f"trim=start_frame={i},setpts=(PTS-STARTPTS)/{speed:.9f},")
    else:
        args = (["-ss", f"{(i - 0.5) / info.fps:.6f}"] if i else []) + info.inputs()
        first = f"setpts=(PTS-STARTPTS)/{speed:.9f},"
    graph = f"[0:v:0]{shape(first)}[a]"
    if result:
        at = (i / info.fps - result.start) / speed - 0.5 / result.fps
        args += (["-ss", f"{at:.6f}"] if at > 0 else []) + sequence_input(result.output, result.fps)
        graph += f";[1:v:0]{shape('')}[b];[a][b]vstack=shortest=1[o]"
    return Reader(args + ["-filter_complex", graph, "-map", "[o]" if result else "[a]", "-pix_fmt", "rgb24", "-an", "-sn"]
                  + (["-frames:v", str(count)] if count else []), w * h * 3 * (2 if result else 1))


def to_planes(b: bytes, w: int, h: int) -> np.ndarray:
    return np.frombuffer(b, np.float32).reshape(3, h, w)


CODECS = {
    "h264": ("H.264 · 8-bit (plays everywhere)", "mp4"),
    "hevc": ("HEVC · keeps 10-bit", "mp4"),
    "prores": ("ProRes 422 HQ · 10-bit (for editing)", "mov"),
    "prores4444": ("ProRes 4444 XQ · 10-bit, full colour", "mov"),
    "exr": ("EXR sequence · half float (VFX, grading)", "exr"),
    "png": ("PNG sequence · 16-bit", "png"),
}
SEQUENCES = ("exr", "png")  # a folder of numbered frames, without sound


def codec_args(codec: str, bit_depth: int):
    if codec == "h264":
        return "yuv420p", ["-c:v", "libx264", "-crf", "16", "-preset", "slow"]
    if codec == "hevc":
        return ("yuv420p10le" if bit_depth > 8 else "yuv420p"), ["-c:v", "libx265", "-crf", "18", "-preset", "medium",
                                                                 "-tag:v", "hvc1", "-x265-params", "log-level=error"]
    if codec == "prores4444":
        return "yuv444p10le", ["-c:v", "prores_ks", "-profile:v", "5", "-vendor", "apl0"]
    return "yuv422p10le", ["-c:v", "prores_ks", "-profile:v", "3"]


def sequence_args(codec: str, info: ClipInfo, out: Path):
    """Numbered frames from 1. The values stay in the source's own curve and primaries; PNG records which ones."""
    file = str(out / f"{out.name.replace('%', '%%')}.%04d.{codec}").replace(str(out), str(out).replace("%", "%%"), 1)
    if codec == "exr":
        return ["-c:v", "exr", "-format", "1", "-compression", "3", "-start_number", "1", file]
    tag = dict(zip(info.color_tags[::2], info.color_tags[1::2]))
    return ["-vf", f"setparams=color_primaries={tag['-color_primaries']}:color_trc={tag['-color_trc']},format=rgb48be",
            "-c:v", "png", "-start_number", "1", file]


class Writer:
    """Encoder: raw float frames in, picture (+ sound, stretched with pitch kept when the speed changes) out."""

    def __init__(self, info: ClipInfo, out: Path, w: int, h: int, enc_fps: float, frames: int, codec: str,
                 tempo: float = 1.0, skip: float = 0.0):
        ffmpeg, _ = tools()
        rate = str(int(enc_fps)) if enc_fps == round(enc_fps) else (info.fps_rational if abs(enc_fps - info.fps) < 1e-9 else str(enc_fps))
        args = [ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gbrpf32le", "-s", f"{w}x{h}",
                "-framerate", rate, "-i", "-"]
        audio = []
        if info.audio_codec and codec not in SEQUENCES:
            args += (["-ss", str(skip)] if skip > 0 else []) + ["-i", str(info.path)]
            keep = ["copy"] if info.audio_codec == "aac" else ["aac", "-b:a:1", "256k"]
            if abs(tempo - 1) < 1e-6:
                audio = ["-map", "1:a:0", "-c:a"] + (["copy"] if info.audio_codec == "aac" else ["aac", "-b:a", "256k"])
            else:
                t, chain = tempo, []
                while t < 0.5:
                    chain.append("atempo=0.5")
                    t /= 0.5
                chain.append(f"atempo={t}")
                audio = ["-map", "1:a:0", "-map", "1:a:0", "-filter:a:0", ",".join(chain), "-c:a:0", "aac", "-b:a:0", "256k",
                         "-c:a:1"] + keep + ["-metadata:s:a:0", "title=TrueCadence (stretched, pitch kept)",
                                             "-metadata:s:a:1", "title=Original (not stretched)",
                                             "-disposition:a:0", "default", "-disposition:a:1", "0"]
            audio += ["-t", str(frames / enc_fps)]  # sound never runs past the picture
        if codec in SEQUENCES:
            out.mkdir(parents=True)
            args += sequence_args(codec, info, out)
        else:
            out.parent.mkdir(parents=True, exist_ok=True)  # --out may name a new folder
            args += self.video_args(codec, info, w, h) + info.color_tags + audio
            args += (["-movflags", "+faststart"] if out.suffix == ".mp4" else []) + [str(out)]
        self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NOWINDOW)

    @staticmethod
    def video_args(codec, info, w, h):
        pix, cargs = codec_args(codec, info.bit_depth)
        cw = w if "444" in pix else w // 2 * 2
        ch = h // 2 * 2 if "420" in pix else h
        crop = "" if (cw, ch) == (w, h) else f"crop={cw}:{ch}:0:0,"  # 4:2:0 needs even sizes: drop, never stretch
        return ["-map", "0:v:0", "-vf", f"{crop}scale=out_color_matrix={info.matrix}:out_range={info.range},format={pix}", *cargs]

    def write(self, planes: np.ndarray):
        try:
            self.p.stdin.write(np.ascontiguousarray(planes, np.float32).tobytes())
        except BrokenPipeError:
            raise RuntimeError("Encoder stopped: " + self.p.stderr.read().decode(errors="replace")[-800:])

    def finish(self):
        self.p.stdin.close()
        err = self.p.stderr.read().decode(errors="replace")
        if self.p.wait() != 0:
            raise RuntimeError("Encoder failed: " + err[-800:])

    def kill(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        self.p.kill()
        self.p.wait()


def suggested_output(info: ClipInfo, codec: str, folder: Path | None = None, extra="") -> Path:
    """clip.mp4 -> clip_truecadence.mp4 next to it (or clip.mp4 in `folder`); _2, _3 ... so nothing is overwritten."""
    ext = CODECS[codec][1]
    base = info.path.stem + ("" if folder else "_truecadence") + extra
    d = Path(folder) if folder else info.path.parent
    ext = "" if codec in SEQUENCES else "." + ext  # a sequence is a folder
    out, n = d / f"{base}{ext}", 2
    while out.exists() or out.resolve() == info.path.resolve():
        out, n = d / f"{base}_{n}{ext}", n + 1
    return out
