# TrueCadence

Fixes repeated and mistimed frames in video (AI-generated clips, frame-rate conversions, screen recordings),
converts to any frame rate with real in-between frames, and can AI-upscale 2× or 4×. Runs on macOS and
Windows (and Linux), on an NVIDIA GPU, an Apple GPU, or the CPU.

**No AI model is included in this repository.** Each model is downloaded from its author's own release the
first time it is needed, checked against a fixed SHA-256, and kept on your computer. See [NOTICE.md](NOTICE.md).

![Ping-pong ball: original stutters, TrueCadence is smooth](docs/pingpong.gif)

*Top: a ball hopping across bars, animated at 16 fps and padded to 24 fps by repeating every other frame, plus two
frozen frames: the motion stutters. Bottom: the same clip after TrueCadence at 50 fps. It found the 64 repeated
frames, put the real ones back on an even clock and made every in-between frame new. Full quality:
[pingpong_compare.mp4](docs/pingpong_compare.mp4). Try it yourself with
[pingpong_original.mp4](docs/pingpong_original.mp4), or make it with `docs/make_pingpong.py`.*

![Timing fix and frame-rate conversion](docs/timing.png)

*A camera pan shot at 16 fps and padded to 24 fps by repeating frames. Each picture stacks the same line of pixels
from every frame, top to bottom, over 1.5 seconds: repeated frames show as stair steps, smooth motion as straight
lines. Real output from TrueCadence.*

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

## How it works

1. **Analyse**: TrueCadence measures how much each frame changes and how far its picture moved since the last one.
   Frames that barely change while their neighbours move are repeats; frames that moved too far or too little are
   early or late; sudden changes of picture are cuts. A small subject on a still background counts too: each shot is
   judged against its own noise level.
2. **Plan**: it works out when each real frame should have been shown on an even clock, keeping cuts, deliberate
   freezes and real speed changes.
3. **Render**: frames that land on that clock are copied; every other frame of the new rate is made by RIFE from the
   two real frames around it. Optional upscaling runs on every output frame. FFmpeg reads and writes the video.

## 1. Set up (once)

Needs [Python 3.10 or newer](https://www.python.org/downloads/) and about 3 GB of disk space.

```
git clone https://github.com/nzokajohn/truecadence.git
cd truecadence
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
.venv/bin/python -m truecadence clip.mp4 --fps 50
.venv/bin/python -m truecadence clip.mov --fps 119.88 --upscale 2 --upscaler nomos --codec prores --out ~/Renders
.venv/bin/python -m truecadence --help
```

**Rebuild a stretch by hand.** If part of a clip jumps or breaks and isn't caught automatically, give its in and out
frame: both are kept and every frame between them is made new by RIFE, moving smoothly from one to the other. Several
ranges are fine (source frame numbers, e.g. from your editor):

```
.venv/bin/python -m truecadence clip.mp4 --rebuild 120-135,300-310
```

Results go next to the original as `clip_truecadence.mp4` (or into `--out` / the chosen folder). Nothing is ever
overwritten.

## 3. Make an app (optional)

```
python fetch.py --no-models
.venv/bin/python package.py            # macOS  -> dist/TrueCadence.app
.venv\Scripts\python package.py        # Windows -> dist\TrueCadence\TrueCadence.exe
```

The app bundles Python, PyTorch and FFmpeg, but no model: it downloads them on first use into
`~/Library/Application Support/TrueCadence/models` (macOS) or `%LOCALAPPDATA%\TrueCadence\models` (Windows).
Set `TRUECADENCE_MODELS` to use another folder. The app also works from a terminal: give it the same arguments as
the command line.

An app is built for the system it is built on. To get both without owning both, use the GitHub workflow in
`.github/workflows/build.yml`: on GitHub open **Actions → build-apps → Run workflow**, and download the macOS and
Windows zips from the finished run. The macOS app is not signed: the first time, right-click it and choose **Open**.

## 4. DaVinci Resolve script

**TrueCadence for DaVinci Resolve** (`resolve/TrueCadence.lua`) adds **Workspace → Scripts → TrueCadence** to
Resolve's Edit page. It sends the selected timeline clips (or the clip under the playhead, or selected media pool clips)
through TrueCadence and brings the results back.

You don't need any other app: the script runs this copy of TrueCadence (the code you cloned, or the app you made with
`package.py`). Install it once, after step 1:

- From the window: click **Install DaVinci Resolve script**.
- Or from the command line: `.venv/bin/python -m truecadence --install-resolve` (Windows:
  `.venv\Scripts\python -m truecadence --install-resolve`). A packaged app takes the same flag:
  `TrueCadence.exe --install-resolve`.

This writes `TrueCadence.lua` into Resolve's scripts folder, filled in with the path of this copy of TrueCadence:

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Edit` |
| Windows | `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Edit` |
| Linux | `~/.local/share/DaVinciResolve/Fusion/Scripts/Edit` |

Restart Resolve if it was open. Install again if you move or re-clone the folder.

**Using it**

1. On the Edit page, select clips (or park the playhead on one), then **Workspace → Scripts → TrueCadence**.
2. Pick the settings, the same as in the window: frame rate (timeline rate, same as source, a preset, or Custom
   1–240), speed (normal, ½ or ¼ slow motion), AI upscale (SPAN or Nomos2), format (ProRes 422 HQ, HEVC, H.264),
   sensitivity. Click **Render**. The window shows progress; **Cancel** stops it and deletes the half-written file.
3. Each result is saved next to the original as `clip_truecadence_50fps.mov` (never overwriting anything) and:
   - **timeline clips**: added as a new take on the same clip, in sync. Right-click → **Take Selector** to switch
     between the original and the fixed take;
   - **media pool clips**, and slow motion (which changes the clip's length): imported into the current bin.
4. The fixed clip has markers: green = repeated or broken frames that were replaced, blue = cut, cyan = extension
   seam. Hover one for the details.

**How it works**: the script is a small Lua file run by Resolve. It doesn't process video itself. It starts the
TrueCadence command line in the background on the clip's source file, reads its progress, then imports the result
and adds the take and markers through Resolve's scripting API. All processing happens in TrueCadence, on your GPU.

Tested with DaVinci Resolve Studio 21.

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
.venv/bin/python -m truecadence --selftest
```

## Links

- Website: [www.nzokajohn.com](https://www.nzokajohn.com)

## Licence

TrueCadence's code: MIT ([LICENSE](LICENSE)). Models and FFmpeg have their own licences: [NOTICE.md](NOTICE.md).
