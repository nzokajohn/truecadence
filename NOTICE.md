# Third-party components

## AI models: not in this repository

No model file is stored in this repository or packed into the built app. On first use each one is downloaded
from its author's own release, checked against a fixed SHA-256 (`truecadence/models.py`), and kept on the
user's computer. Their licences apply to that copy:

| Model | Use | Licence | Downloaded from |
|---|---|---|---|
| RIFE v4.26 (Practical-RIFE, by hzwer) | new in-between frames | MIT (`licenses/Practical-RIFE-LICENSE.txt`) | https://github.com/hzwer/Practical-RIFE (Google Drive link in its README) |
| 2xNomosUni_span_multijpg, 4xNomosUni_span_multijpg (by Philip Hofmann) | AI upscale (SPAN) | CC BY 4.0 | https://github.com/Phhofm/models |
| 4xNomos2_realplksr_dysample (by Philip Hofmann) | AI upscale (Nomos2) | CC BY 4.0 | https://github.com/Phhofm/models |

## Code

| Component | Where | Licence / origin |
|---|---|---|
| RIFE 4.25/4.26 network layout | `truecadence/rife.py` | laid out to load the Practical-RIFE weights; Practical-RIFE is MIT (`licenses/Practical-RIFE-LICENSE.txt`) |
| SPAN network (Wan et al., 2024) | `truecadence/sr_archs.py` | re-implemented from the paper — https://github.com/hongyuanyu/SPAN |
| RealPLKSR + DySample (Lee et al. 2024; Liu et al. 2023) | `truecadence/sr_archs.py` | re-implemented from the papers — https://github.com/dslisleedh/PLKSR · https://github.com/tiny-smart/dysample |
| certifi (web certificates for the model download) | installed by `fetch.py`, included in a built app | MPL 2.0, unchanged — https://github.com/certifi/python-certifi |
| Everything else | | MIT (`LICENSE`) |

## FFmpeg

TrueCadence runs FFmpeg as a separate program (it is not linked into TrueCadence's code). From source it uses the
FFmpeg on your PATH, or a static build fetched by the `static-ffmpeg` package
(https://github.com/zackees/ffmpeg_bins). The app built by `package.py` includes that FFmpeg build: on macOS
FFmpeg 7.0 under the GPL v2 or later (`licenses/GPLv2.txt`), on Windows FFmpeg 8.0 under the GPL v3
(`licenses/GPLv3.txt`). Both are built with `--enable-gpl` and without `--enable-nonfree`, so they may be shared.
FFmpeg's own notice: `licenses/FFmpeg-LICENSE.txt`.

Source code: FFmpeg https://ffmpeg.org/releases/ (ffmpeg-7.0.tar.xz, ffmpeg-8.0.tar.xz) · x264
https://code.videolan.org/videolan/x264 · x265 https://bitbucket.org/multicoreware/x265_git · zimg
https://github.com/sekrit-twc/zimg · the other libraries are listed by `ffmpeg -buildconf`. If you share a built
app, pass these links on with it.

## Mac app download (GitHub Releases)

The ready-made Mac app on the Releases page is a separate, native build (Swift and Core ML). It includes:

- the RIFE v4.26 and Nomos models listed above, converted to Core ML with their weights unchanged
  (RIFE: MIT; Nomos: CC BY 4.0, by Philip Hofmann, https://github.com/Phhofm/models);
- FFmpeg 7.0 and FFprobe 7.0 (GPL v2 or later, built without `--enable-nonfree`), with the source links above.

Written offer: for three years after a Mac app release, anyone can ask for the complete corresponding source of
the FFmpeg build it includes through https://www.nzokajohn.com, and it will be supplied for no more than the cost
of sending it. The licence texts are inside the app: TrueCadence.app → Contents → Resources → licenses.

## Free to use

TrueCadence is free to use, for personal and commercial work, with no warranty (see `LICENSE`).
