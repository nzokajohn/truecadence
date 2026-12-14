# Steadyframe

Fixes repeated and mistimed frames in video (AI-generated clips, frame-rate conversions, screen recordings),
converts to any frame rate with real in-between frames, and can AI-upscale 2× or 4×. Runs on macOS and
Windows (and Linux), on an NVIDIA GPU, an Apple GPU, or the CPU.

**No AI model is included in this repository.** Each model is downloaded from its author's own release the
first time it is needed, checked against a fixed SHA-256, and kept on your computer. See [NOTICE.md](NOTICE.md).

![Timing fix and frame-rate conversion](docs/timing.png)

*A camera pan shot at 16 fps and padded to 24 fps by repeating frames. Each picture stacks the same line of pixels
from every frame, top to bottom, over 1.5 seconds: repeated frames show as stair steps, smooth motion as straight
lines. Real output from Steadyframe.*

![Upscaler comparison](docs/upscale.png)

*A detailed test pattern, halved, then upscaled 2× back to full size with each method, next to the original.*

## What it does

- **Timing fix**: finds repeated frames inside motion and frames that arrive early or late, and puts every frame
  back on an even clock. Cuts, deliberate freezes, dissolves and real speed changes are left as they are.
- **Frame rate**: 24, 25, 30, 48, 50, 60 or any custom rate from 1 to 240 fps. New frames are made with RIFE v4.26;
  frames are never blended across a cut.
- **Slow motion**: ½ or ¼ speed, all new frames from the AI. The sound is stretched with pitch kept, and the original
  sound is kept as a second track.
- **AI upscale**: 2× or 4×, with SPAN or Nomos2. Each upscaler draws detail its own way: try them on a short piece
  of your clip and keep the one that suits it.
- **Output**: H.264 (8-bit), HEVC (keeps 10-bit) or ProRes 422 HQ. Colour tags (Rec.709, Rec.2020, HLG, PQ) and
  phone rotation are kept, sound is carried over.

## 1. Set up (once)

Needs [Python 3.10 or newer](https://www.python.org/downloads/) and about 3 GB of disk space.

```
git clone https://github.com/nzokajohn/steadyframe.git
cd steadyframe
python fetch.py
```

`fetch.py` makes a private Python environment in `.venv`, installs PyTorch (the NVIDIA build if it sees an NVIDIA
GPU), fetches FFmpeg if you don't have it, and downloads the models (about 60 MB) into `models/`.
`python fetch.py --no-models` skips the models; they then download on first use.

On Windows use `py fetch.py` if `python` is not found.

## 2. Run

Window:

```
.venv/bin/python run_gui.py            # macOS / Linux
.venv\Scripts\python run_gui.py        # Windows
```

Command line:

```
.venv/bin/python -m steadyframe clip.mp4 --fps 50
.venv/bin/python -m steadyframe clip.mov --fps 119.88 --upscale 2 --upscaler nomos --codec prores --out ~/Renders
.venv/bin/python -m steadyframe --help
```

Results go next to the original as `clip_steadyframe.mp4` (or into `--out` / the chosen folder). Nothing is ever
overwritten.

## 3. Make an app (optional)

```
python fetch.py --no-models
.venv/bin/python package.py            # macOS  -> dist/Steadyframe.app
.venv\Scripts\python package.py        # Windows -> dist\Steadyframe\Steadyframe.exe
```

The app bundles Python, PyTorch and FFmpeg, but no model: it downloads them on first use into
`~/Library/Application Support/Steadyframe/models` (macOS) or `%LOCALAPPDATA%\Steadyframe\models` (Windows).
Set `STEADYFRAME_MODELS` to use another folder. The app also works from a terminal: give it the same arguments as
the command line.

An app is built for the system it is built on. To get both without owning both, use the GitHub workflow in
`.github/workflows/build.yml`: on GitHub open **Actions → build-apps → Run workflow**, and download the macOS and
Windows zips from the finished run. The macOS app is not signed: the first time, right-click it and choose **Open**.

## Speed

Measured on an Apple M-series Mac (Apple GPU), 121-frame 1080p clip:

| Job | Time | Speed |
|---|---|---|
| Timing fix + 24 → 50 fps | 12 s | about 21 output frames per second |
| SPAN 2× (1080p → 4K) | 51 s | about 2.4 frames per second |
| Nomos2 2× (1080p → 4K) | 697 s | about 6 seconds per frame |

A 4K iPhone clip, 59.94 → 50 fps (429 frames), took 161 s. Times on other machines differ; on the CPU alone,
upscaling is much slower.

## Checks

```
.venv/bin/python -m steadyframe --selftest
```

## Links

- Website: [www.nzokajohn.com](https://www.nzokajohn.com)

## Licence

Steadyframe's code: MIT ([LICENSE](LICENSE)). Models and FFmpeg have their own licences: [NOTICE.md](NOTICE.md).
