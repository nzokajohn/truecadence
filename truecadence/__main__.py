"""Command line: python -m truecadence clip.mp4 [--fps 50] [--upscale 2 --upscaler span|nomos] [--codec hevc]"""
import argparse
import os
import sys
from pathlib import Path

from .media import CODECS
from .render import Settings, process


def main():
    p = argparse.ArgumentParser(prog="truecadence", description="Fix repeated and mistimed frames, convert frame rate, "
                                                                 "optionally AI-upscale.")
    p.add_argument("clips", nargs="*", type=Path)
    p.add_argument("--fps", type=float, help="output frame rate (any value 1-240); default: keep the source rate")
    p.add_argument("--slow", type=int, choices=[1, 2, 4], default=1, help="slow motion: 2 = half speed, 4 = quarter")
    p.add_argument("--upscale", type=int, choices=[1, 2, 4], default=1)
    p.add_argument("--upscaler", choices=["span", "nomos"], default="span")
    p.add_argument("--codec", choices=list(CODECS), default="hevc")
    p.add_argument("--out", type=Path, help="folder for the results (default: next to each original)")
    p.add_argument("-o", "--output", type=Path, help="exact output file (one clip only)")
    p.add_argument("--sensitivity", type=float, default=1.0, help="0.5-4: higher finds smaller timing faults (above 2: slips down to about a fifth of a frame)")
    p.add_argument("--rebuild", default="", help="e.g. 120-135,300-310: keep frames 120 and 135, make every frame "
                                                  "between them new (for a jump or broken stretch; source frame numbers)")
    p.add_argument("--keep", default="", help="e.g. 140,212: leave these source frames exactly as they are "
                                               "(dismiss detections you don't want smoothed)")
    p.add_argument("--cut", default="", help="e.g. 96: a new shot starts at these source frames")
    p.add_argument("--no-cut", default="", help="e.g. 96: these found cuts are not cuts")
    p.add_argument("--repeat", default="", help="e.g. 51: these frames repeat the one before: replace them with new ones")
    p.add_argument("--conform", action="store_true", help="24 -> 25: reach a rate up to 5%% higher by playing slightly faster, "
                                                          "without new frames (sound stretched, pitch kept)")
    p.add_argument("--section", default="", help="e.g. 240-312: render only these source frames (a quick test)")
    p.add_argument("--use-real", default="", help="e.g. 131.5,140: at these source positions use the nearest real frame "
                                                   "instead of a new one (positions as listed under 'may ghost')")
    p.add_argument("--safe-risky", action="store_true", help="do that at every new frame that may ghost")
    g = p.add_argument_group("advanced (all off by default)")
    g.add_argument("--deflicker", type=int, choices=[0, 1, 2], default=0, help="calm boiling textures: 1 light, 2 strong")
    g.add_argument("--color-match", action="store_true", help="smooth sudden colour or exposure jumps")
    g.add_argument("--shutter", type=float, default=0, help="motion blur: shutter angle 1-360 (180 = film look)")
    g.add_argument("--steady", action="store_true", help="smooth small camera wobble (crops in 2%%)")
    g.add_argument("--grain", type=int, choices=[0, 1, 2, 3], default=0, help="film grain: 1 light, 2 medium, 3 heavy")
    g.add_argument("--gauge", type=int, choices=[16, 35, 65], default=35, help="grain size: 16, 35 or 65 mm film")
    g.add_argument("--trim-still", action="store_true", help="cut still frames at the very start and end, keeping one")
    g.add_argument("--deband", action="store_true", help="smooth the steps in skies and soft gradients (8-bit sources)")
    g.add_argument("--layers", action="store_true", help="separate moving subjects (experimental, slow): less smear around "
                                                         "fast subjects where it works, unchanged elsewhere")
    g.add_argument("--match-look", type=Path, help="match colour and exposure to this clip")
    g.add_argument("--loop", action="store_true", help="the end flows back into the start")
    p.add_argument("--markers", type=Path, help="write review markers (JSON) here (one clip only)")
    p.add_argument("--progress", action="store_true", help="print progress lines (used by the Resolve script)")
    p.add_argument("--log", type=Path, help="write all output to this file (window apps have no console)")
    p.add_argument("--install-resolve", action="store_true", help="install the DaVinci Resolve script and exit")
    p.add_argument("--selftest", action="store_true", help="run the built-in checks and exit")
    a = p.parse_args()
    if a.log:
        sys.stdout = sys.stderr = open(a.log, "a", buffering=1, encoding="utf-8")
    if a.selftest:
        from .timing import self_test
        self_test()
        from .effects import self_test
        self_test()
        return
    if a.install_resolve:
        from .resolve import install
        print(f"Installed {install()}\nIn Resolve: Workspace > Scripts > TrueCadence (restart Resolve if it was open).")
        return
    if a.fps is not None and not 1 <= a.fps <= 240:
        p.error("--fps must be between 1 and 240")
    if (a.output or a.markers) and len(a.clips) != 1:
        p.error("-o and --markers take one clip")
    if not 0 <= a.shutter <= 360:
        p.error("--shutter must be between 0 and 360")
    if a.match_look and not a.match_look.is_file():
        p.error(f"--match-look: no such file: {a.match_look}")
    section = None
    if a.section:
        lo, _, hi = a.section.partition("-")
        if not (lo.isdigit() and hi.isdigit() and int(hi) > int(lo)):
            p.error("--section needs first-last source frame, e.g. 240-312")
        if a.markers:
            p.error("--markers needs the whole clip, not --section")
        section = (int(lo), int(hi))
    try:
        real = tuple(float(x) for x in a.use_real.split(",") if x.strip())
    except ValueError:
        p.error("--use-real needs numbers, e.g. 131.5,140")
    rebuild = []
    for r in filter(None, a.rebuild.split(",")):
        lo, _, hi = r.partition("-")
        if not (lo.isdigit() and hi.isdigit() and int(hi) > int(lo) + 1):
            p.error(f"--rebuild: '{r}' is not in-out with at least one frame between, e.g. 120-135")
        rebuild.append((int(lo), int(hi)))

    def frames(text):
        return tuple(int(k) for k in text.split(",") if k.strip().isdigit())
    if not 0.5 <= a.sensitivity <= 4:
        p.error("--sensitivity must be between 0.5 and 4")
    s = Settings(a.fps, a.slow, a.upscale, a.upscaler, a.codec, a.out, a.sensitivity, a.output, tuple(rebuild), frames(a.keep),
                 section, real, a.safe_risky, a.shutter, a.deflicker, a.color_match, a.steady, a.grain, a.gauge, a.trim_still,
                 a.deband, a.match_look, a.loop, a.conform, frames(a.cut), frames(a.no_cut), frames(a.repeat), layers=a.layers)
    prog = lambda stage, f: None
    if a.progress:  # read by the Resolve script (PID for Cancel, then percentages)
        print(f"PID:{os.getpid()}", flush=True)
        last = [None]

        def prog(stage, f):
            line = f"{'analyzing' if stage == 'analyse' else 'rendering'} {int(f * 100)}%"
            if line != last[0]:
                print(line, flush=True)
                last[0] = line
    for c in a.clips:
        process(c, s, prog, markers=a.markers)


if __name__ == "__main__":
    main()
