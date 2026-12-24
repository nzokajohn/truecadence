<img src="assets/icon.png" width="96" alt="TrueCadence logo">

# TrueCadence

Fixes repeated and mistimed frames in video (AI-generated clips, frame-rate conversions, screen recordings),
converts to any frame rate with real in-between frames, and can AI-upscale 2× or 4×. Runs on macOS and
Windows (and Linux), on an NVIDIA GPU, an Apple GPU, or the CPU.

**No AI model is included in this repository.** Each model is downloaded from its author's own release the
first time it is needed, checked against a fixed SHA-256, and kept on your computer. See [NOTICE.md](NOTICE.md).

Vibe coded by [www.nzokajohn.com](https://www.nzokajohn.com)

## Download

**Mac (Apple Silicon, macOS 13 or newer):** download `TrueCadence.dmg` from
[Releases](https://github.com/nzokajohn/truecadence/releases/latest), open it and drag TrueCadence into
Applications. It is free and not notarized by Apple, so the first time:

1. Double-click TrueCadence. macOS says it cannot be opened: click **Done** (not Move to Bin).
2. Open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to TrueCadence.
   On macOS 14 or older you can instead right-click the app and choose **Open**.

After that it opens normally. **Windows and Linux:** run it from this code (below) or build the app yourself
([Make an app](#3-make-an-app-optional)).

![Ping-pong ball: original stutters, TrueCadence is smooth](docs/pingpong.gif)

*Top: a ball hopping across bars, animated at 16 fps and padded to 24 fps by repeating every other frame, plus two
frozen frames: the motion stutters. Bottom: the same clip after TrueCadence at 50 fps. It found the 64 repeated
frames, followed the ball to put every real frame back on an even clock, and made the in-between frames new.
Smoothness check: 161 uneven frames before, 0 after. Full quality:
[pingpong_compare.mp4](docs/pingpong_compare.mp4). Try it yourself with
[pingpong_original.mp4](docs/pingpong_original.mp4), or make it with `docs/make_pingpong.py`.*

![24 fps against 240 fps, slowed down](docs/city.gif)

*24 → 240 fps, slowed 4.8× so the difference shows. Top: the 24 fps original, 24 pictures a second. Bottom: the same
clip after TrueCadence, with 9 new frames between every two real ones. Full quality, first at real speed, then 4× slower with
every frame of the 240 shown: [city_compare.mp4](docs/city_compare.mp4). The files themselves:
[city_24fps.mp4](docs/city_24fps.mp4) and [city_240fps.mp4](docs/city_240fps.mp4) (at real speed, 240 fps needs a screen
that can show it). Made with `--fps 240 --layers`: [Separate moving subjects](#separate-moving-subjects-experimental) keeps the
windows clean around the ball. 855 new frames took 15 minutes on an Apple M-series Mac, against 26 s without that option.
Against the same scene drawn at a true 240 fps the result measures 36.0 dB on average, 35.4 without it. The last few frames of a clip hold the last picture: there is
nothing after it to move toward.*

![Timing fix and frame-rate conversion](docs/timing.png)

*A camera pan shot at 16 fps and padded to 24 fps by repeating frames. Each picture stacks the same line of pixels
from every frame, top to bottom, over 1.5 seconds: repeated frames show as stair steps, smooth motion as straight
lines. Real output from TrueCadence.*

![Variable frame rate recording, before and after](docs/variable_rate.png)

*The same view of a recording with a variable frame rate, where about a third of the frames are missing. Smoothness check:
83 uneven frames before, 2 after.*

![Upscaler comparison](docs/upscale.png)

*A detailed test pattern, halved, then upscaled 2× back to full size with each method, next to the original.*

## What it does

- **Timing fix**: finds repeated frames inside motion and frames that arrive early or late, and puts every frame
  back on an even clock. Cuts, deliberate freezes, dissolves and real speed changes are left as they are.
- **Dropped-frame judder**: clips cut from 30 fps to 24 by dropping frames (some AI generators do this) move a bigger
  step every 4th frame, over and over. TrueCadence finds that rhythm (also while the movement speeds up, slows down
  or pauses) and evens it out.
- **Small subjects**: a ball, a cursor or another small thing moving over a still background is followed on its own.
- **Phone and screen recordings**: clips with a variable frame rate are put on an even clock, and the moments where
  the recording had no new frame are filled with new ones. The sound stays in sync.
- **Test first**: render 5 frames, 1 second or 3 seconds with the current settings before the whole clip.
- **Smoothness check**: every render is measured like the source and reports how many uneven frames there were before
  and after.
- **Frames to check**: new frames that may ghost are listed, and at each one you can use the nearest real frame instead.
- **Frame rate**: 24, 25, 30, 48, 50, 60 or any custom rate from 1 to 240 fps. New frames are made with RIFE v4.26;
  frames are never blended across a cut.
- **Slow motion**: ½ or ¼ speed, all new frames from the AI. The sound is stretched with pitch kept, and the original
  sound is kept as a second track.
- **AI upscale**: 2× or 4×, with SPAN or Nomos2. Each upscaler draws detail its own way: try them on a short piece
  of your clip and keep the one that suits it.
- **Advanced effects**: calm boiling textures, colour jumps, motion blur, camera wobble, film grain, still ends,
  banding, matching the look of another clip, seamless loop. All off by default; see [below](#advanced-effects).
- **Analysis in the window**: motion per frame as a graph, what was found and where, a player that compares the original with
  tests and renders, and marks by hand. See [below](#the-window-explained).
- **24 → 25 without new frames**: `--conform` plays the clip slightly faster instead (sound stretched, pitch kept).
- **Output**: H.264 (8-bit), HEVC (keeps 10-bit), ProRes 422 HQ, ProRes 4444 XQ, or numbered EXR or 16-bit PNG frames. Colour tags (Rec.709, Rec.2020, HLG, PQ) and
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
On a Mac, Python from that page has all it needs; Homebrew's also needs `brew install python-tk`.

```
git clone https://github.com/nzokajohn/truecadence.git
cd truecadence
python3 fetch.py       # macOS / Linux
py fetch.py            # Windows
```

`fetch.py` makes a private Python environment in `.venv`, installs PyTorch (the NVIDIA build if it sees an NVIDIA
GPU), fetches FFmpeg if you don't have it, and downloads the models (about 60 MB) into `models/`.
Add `--no-models` to skip the models; they then download on first use.

**On Windows, without typing:** double-click `install_windows.bat` (once, and again after an update), then
`start_windows.bat` to open the window. If Python is missing, the first one offers to
install it.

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

**Leave a frame as it is.** Higher sensitivity finds smaller slips, also ones you may not want smoothed. List those
source frames and they are kept exactly as they are:

```
.venv/bin/python -m truecadence clip.mp4 --sensitivity 3 --keep 140,212
```

**More marks by hand**: `--cut 96` (a new shot starts here), `--no-cut 96` (that is not a cut), `--repeat 51` (this frame is
a repeat). In the window: right-click a frame on the graph.

Results go next to the original as `clip_truecadence.mp4` (or into `--out` / the chosen folder). Nothing is ever
overwritten.

### What sensitivity finds

Measured on test clips with known faults planted in a camera pan (8 of each), on a clean clip for false alarms:

| Fault | 0.5× | Default | 1.5× | 2× | 3× | 4× |
|---|---|---|---|---|---|---|
| Repeated frame | 100% | 100% | 100% | 100% | 100% | 100% |
| Skipped frame (jump) | 0% | 100% | 100% | 100% | 100% | 100% |
| Frame ½ a frame late | 0% | 100% | 100% | 100% | 100% | 100% |
| Frame 0.3 of a frame late | 0% | 0% | 0% | 100% | 100% | 100% |
| Frame 0.2 of a frame late | 0% | 0% | 0% | 0% | 100% | 100% |
| Frame 0.1 of a frame late | 0% | 0% | 0% | 0% | 0% | 0% |
| False alarms on the clean clip | 0 | 0 | 0 | 0 | 0 | 0 |

In a camera move, slips under about 0.15 of a frame are below what the analysis can tell apart from normal motion.

### Small subject, still background

Same faults, 8 of each, on a ball moving over a plain still background:

| Fault | Default | 1.5× | 2× | 3× | 4× |
|---|---|---|---|---|---|
| Repeated frame | 100% | 100% | 100% | 100% | 100% |
| Skipped frame (jump) | 100% | 100% | 100% | 100% | 100% |
| Frame ½ a frame late | 100% | 100% | 100% | 100% | 100% |
| Frame 0.3 of a frame late | 0% | 100% | 100% | 100% | 100% |
| Frame 0.2 of a frame late | 0% | 0% | 100% | 100% | 100% |
| Frame 0.1 of a frame late | 0% | 0% | 0% | 0% | 100% |
| False alarms on the clean clip | 0 | 0 | 0 | 0 | 0 |

Harder pictures are less even: with a textured background and film grain, 7 of 8 repeats are found, and 4× gives
about 25 false alarms where 3× gives none. Two limits:

- **Several small subjects moving at once** over a still background: repeated frames are found, skips and late frames
  mostly not. Rebuild those stretches by hand.
- **Flickering light** can be taken for repeated frames. Lower the sensitivity, or list the frames with `--keep`.

## Test, check, finish

**Test a piece first.** `--section` renders only those source frames, with sound, as `clip_truecadence_test.mp4`. Run it
with different settings or upscalers and compare:

```
.venv/bin/python -m truecadence clip.mp4 --section 240-312 --upscale 2 --upscaler span
.venv/bin/python -m truecadence clip.mp4 --section 240-312 --upscale 2 --upscaler nomos
```

In the window: select a clip, go to a frame, **Test from here: 5 frames**. The result plays next to the original.

**Smoothness check.** When a render is done its file is analysed the same way as the source, and the log says for
example `smoothness check: uneven frames 20 before, 4 after`. It counts repeated, broken and mistimed frames and jumps.
It measures timing only, not picture quality.

**Frames to check.** Where the two real frames around a new one disagree (fast hands, morphing), the new frame may
ghost. Those are listed by source position. Use the nearest real frame at the ones you pick, or at all of them:

```
.venv/bin/python -m truecadence clip.mp4 --use-real 131.5,140
.venv/bin/python -m truecadence clip.mp4 --safe-risky
```

A real frame there means a tiny stutter instead of a smear. In the window, **Frames to check…** shows each one with
its picture; mark lines and click **Render again with these**.

**Long renders.** The computer is kept from going to sleep while rendering (the screen may still turn off; a closed
laptop lid still sleeps). When the batch is done and the window isn't in front, you get a notice (macOS and Linux) and
a sound. On Linux this uses `systemd-inhibit` and `notify-send` if they are installed.

## Advanced effects

All off by default: turn on only what a clip needs. In the window, click **Advanced**; the Resolve script has the same ones.

| In the window | Command line | What it does |
|---|---|---|
| Calm boiling textures | `--deflicker 1` or `2` | Steadies shimmering skin, hair, grass and green-screen edges in AI clips |
| Smooth colour jumps | `--color-match` | Eases sudden exposure or colour steps where AI generations were joined |
| Motion blur | `--shutter 180` | Camera-like blur from the real motion; 180° is the film look |
| Steady camera wobble | `--steady` | Smooths small shakes in AI camera moves; real pans pass through. Crops in 2% |
| Film grain, grain size | `--grain 1`–`3`, `--gauge 16`/`35`/`65` | Colourless grain on the final picture |
| Play safe on risky frames | `--safe-risky` | Uses the nearest real frame where a new one would likely ghost |
| Separate moving subjects (experimental) | `--layers` | Less smear around a fast subject; see [below](#separate-moving-subjects-experimental) |
| Trim still start and end | `--trim-still` | Cuts frames that stand still at the very start and end, keeping one; sound is cut to match |
| Remove banding | `--deband` | Smooths the steps in skies and soft gradients of 8-bit footage |
| Match look to a clip | `--match-look other.mp4` | Matches colour and exposure to another clip |
| Seamless loop | `--loop` | The end flows back into the start; the clip gets up to 0.5 s shorter |

![Motion blur, film grain, match look and remove banding, off and on](docs/advanced.png)

*Real output, off and on.*

Extra time on the 121-frame 1080p clip from [Speed](#speed) (timing fix alone: 6 s): motion blur 5× as long, calm
boiling textures 1.5×, the others a second or two.

### Separate moving subjects (experimental)

![Two new frames of the city demo, option off and on](docs/layers.png)

*Two new frames from the 24 → 240 fps demo, option off and on.*

When something crosses the picture fast, the background around it can smear, because one motion has to fit both. With this
on, the subject is cut out of the two real frames, the background behind it is rebuilt from the frames just before and
after, where that spot was free, and the subject is put back on top.

It only steps in where its own checks pass: the frames agree on the background, and the cut-out is the same in both real
frames. Everywhere else the new frame stays as it was, so on many shots nothing changes. In tests it helped with a clear,
solid subject over a background that moves evenly; on noisy scenes it rarely stepped in, and on a real shot with a moving
camera not at all.

It is slow. The 960×540 demo took 15 minutes instead of 26 s with the Python version on an Apple M-series Mac, and 54 s
instead of 16 s in the Mac app. A 1080p shot took about 17× as long in the Mac app, with nothing changed. Try it with **Test from here** first.

For the result of Remove banding to keep its fine steps, save as ProRes: H.264 is 8-bit, and HEVC is 10-bit only when the
source is.

## The window, explained

### Windows and Linux (`run_gui.py`, also runs on macOS)

![TrueCadence on Windows](docs/windows_analysis.png)

*On Windows: a 3-second test next to the original.*

Drop clips or whole folders anywhere in the window. Every clip is analysed as soon as you add it; the list at the bottom
shows how many frames need fixing and how far its render is. For the selected clip:

- **Numbers**: repeated frames, mistimed frames and jumps, glitch frames, scene cuts, holds kept. They follow
  *Sensitivity* at once.
- **Picture**: **Play** (space bar) runs the clip, without sound. Under **Compare with**, pick a test or a finished render:
  the original is left of the white line, the result right of it. Drag the line.
- **Test from here** (5 frames to compare upscalers, 1 or 3 seconds to judge motion) renders a short piece with the settings as they are and plays it next to the original. Make
  several with different settings and switch between them.
- **Graph**: motion per frame, with the same colours as the numbers. Click or drag to go to a frame, wheel to zoom, **Next problem**
  to jump from one finding to the next.
- **Marks by hand**: **Rebuild a stretch** (or Shift + drag on the graph) makes everything between the first and the last
  frame new; it asks first when that is more than a second. Right-click a frame: leave it as it is, *New shot starts here*, *Not a cut*, *Repeated frame*. The next render uses
  them, and **Clear marks** shows how many there are.

**Render** does the clips selected in the list, or all of them when none is selected. The window remembers the
last settings and has presets (**Preset**: *Save as…*, *Delete*, *Open with it*), kept in
`truecadence_settings.json` next to the `models` folder. The Resolve script remembers its last settings too.

### TrueCadence for Mac

A separate native app with the same engine and settings. Only there: Apple's upscaler, EXR and PNG sequences as a *source*,
transparency (alpha), and the warning for on-screen text that changes.

![TrueCadence main window](docs/app_window.png)

- **Viewer** (top left): plays the clip. Buttons under it: go to start, step back a frame, play, step forward,
  go to end, and before/after comparison zoom. Time code on the left, frame number on the right.
- **Motion per frame** (the graph under the viewer): how far the picture moves at every frame, one dot per frame.
  Repaired frames are coloured. Pinch or scroll to zoom in, click to jump to a frame.
  - **Rebuild a stretch**: when zoomed in, drag across the graph to draw a box (the green box in the picture). Its
    edges snap to real frames and have handles to make it shorter or longer, like a crop tool. The in and out frames
    are kept and every frame between them is made new.
  - **Right-click a dot** for that frame's options: *Don't smooth this frame* (dismiss a detection), *New shot
    starts here*, *Not a cut*, *Repeated frame: replace with a new one*, remove a rebuild box, or clear your marks.
- **Clip** (right): name, size, frame rate, length, colour.
- **Analysis**: what was found: repeated frames, mistimed frames and jumps, scene cuts, deliberate holds that are
  kept. **Sensitivity** under it goes from Gentle (0.5×) to Thorough (4×); above 2× it finds slips down to about a
  fifth of a frame.
- **Conversion · all clips**: frame rate (keep, a preset or custom 1–240 fps), AI upscale (SPAN, Nomos2 or Apple;
  2× or 4×), speed (normal, ½ or ¼ slow motion).
- **Preset** (top of Conversion): every setting is remembered between launches. Save the current settings under a
  name, switch between saved presets, choose which one the app opens with (else the last settings used), delete one,
  or reset everything to factory.
- **Advanced**: closed by default; the number shows how many options are on.
- **Result**: what will be written, **Output settings…** for format and folder, and **Render this clip**. The note
  after a render has the smoothness check.
- **Test from the playhead** (5 frames to compare upscalers, 1 or 3 seconds to judge motion): renders a short piece with the settings as they are and plays it in the viewer
  next to the original. Make several with different settings; **Showing** switches between them and the full render.
- **Frames to check**: the new frames that may ghost, also marked red on the graph. Click one to see it, tick
  **Real frame** where the nearest real frame should be used, and render again.
- **Batch** (bottom): every clip you dropped in. **Render selected** renders the clips selected there (⌘-click or
  ⇧-click to select more); **Render all waiting** does every clip.
- **Closing during a render** asks first, in both windows: keep rendering, or terminate. Terminating deletes the
  unfinished file and keeps the clips already finished.

<img src="docs/app_settings.png" width="320" align="right" alt="Settings panel with Advanced open">

<img src="docs/app_check.png" width="280" alt="Test render, Showing menu and Frames to check list">

**Advanced** (open on the right), all off by default:

- **Calm boiling textures**: steadies shimmering skin, hair, grass and green-screen edges in AI clips.
- **Smooth colour jumps**: eases sudden exposure or colour steps where AI generations were joined.
- **Motion blur**: camera-like blur from the real motion; the angle sets how long it is (180° is the film look).
- **Alpha background** (Mac app only): for clips with transparency; the colour behind the alpha.
- **Steady camera wobble**: smooths small shakes in AI camera moves; real pans pass through. Crops in 2%.
- **Film grain**: colourless grain on the final picture, from 16mm to 65/70mm.
- **Play safe on risky frames**: where a new frame would likely smear (fast hands, morphing), the nearest real frame
  is used instead. Risky frames are marked red on the graph either way.
- **Separate moving subjects** (experimental): less smear around a fast subject; not for clips with transparency. See
  [above](#separate-moving-subjects-experimental).
- **Trim still start and end**: cuts frames that stand still at the very start and end, keeping one.
- **Remove banding**: smooths steps in skies and soft gradients of 8-bit footage.
- **Match look to a reference clip**: matches colour and exposure of every clip to the one you pick.
- **Seamless loop**: the end flows back into the start.

Every ⓘ in the app opens a short explanation of that part.

<br clear="right">

## 3. Make an app (optional)

```
# macOS -> dist/TrueCadence.app
python3 fetch.py --no-models
.venv/bin/python package.py

# Windows -> dist\TrueCadence\TrueCadence.exe
py fetch.py --no-models
.venv\Scripts\python package.py
```

The app bundles Python, PyTorch and FFmpeg, but no model: it downloads them on first use into
`~/Library/Application Support/TrueCadence/models` (macOS) or `%LOCALAPPDATA%\TrueCadence\models` (Windows).
Set `TRUECADENCE_MODELS` to use another folder. The app also works from a terminal: give it the same arguments as
the command line.

An app is built for the system it is built on. To get both without owning both, use the GitHub workflow in
`.github/workflows/build.yml`: press **Fork** on GitHub, then in your copy open **Actions → build-apps → Run workflow**,
and download the macOS and Windows zips from the finished run. The macOS app is not signed: the first time, open it as described under
[Download](#download).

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
   1–240), speed (normal, ½ or ¼ slow motion, 24 → 25 without new frames), AI upscale (SPAN or Nomos2), format (ProRes 422 HQ, ProRes 4444 XQ, HEVC, H.264),
   sensitivity, and the Advanced effects (*Match look* offers the other clips being processed). Click **Render**. The window shows progress; **Cancel** stops it and deletes the half-written file.
3. Each result is saved next to the original as `clip_truecadence_50fps.mov` (never overwriting anything) and:
   - **timeline clips**: added as a new take on the same clip, in sync. Right-click → **Take Selector** to switch
     between the original and the fixed take;
   - **media pool clips**, and slow motion (which changes the clip's length): imported into the current bin.
4. The fixed clip has markers: green = repeated or broken frames that were replaced, blue = cut, cyan = extension
   seam, red = a new frame that may ghost. Hover one for the details.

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
