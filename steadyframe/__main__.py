"""Command line: python -m steadyframe clip.mp4 [--fps 50] [--upscale 2 --upscaler span|nomos] [--codec hevc]"""
import argparse
from pathlib import Path

from .media import CODECS
from .render import Settings, process


def main():
    p = argparse.ArgumentParser(prog="steadyframe", description="Fix repeated and mistimed frames, convert frame rate, "
                                                                 "optionally AI-upscale.")
    p.add_argument("clips", nargs="*", type=Path)
    p.add_argument("--fps", type=float, help="output frame rate (any value 1-240); default: keep the source rate")
    p.add_argument("--slow", type=int, choices=[1, 2, 4], default=1, help="slow motion: 2 = half speed, 4 = quarter")
    p.add_argument("--upscale", type=int, choices=[1, 2, 4], default=1)
    p.add_argument("--upscaler", choices=["span", "nomos"], default="span")
    p.add_argument("--codec", choices=list(CODECS), default="hevc")
    p.add_argument("--out", type=Path, help="folder for the results (default: next to each original)")
    p.add_argument("--sensitivity", type=float, default=1.0, help="0.5-2: higher finds smaller timing faults")
    p.add_argument("--selftest", action="store_true", help="run the built-in checks and exit")
    a = p.parse_args()
    if a.selftest:
        from .timing import self_test
        self_test()
        return
    if a.fps is not None and not 1 <= a.fps <= 240:
        p.error("--fps must be between 1 and 240")
    s = Settings(a.fps, a.slow, a.upscale, a.upscaler, a.codec, a.out, a.sensitivity)
    for c in a.clips:
        process(c, s)


if __name__ == "__main__":
    main()
