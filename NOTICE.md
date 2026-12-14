# Third-party components

## AI models: not in this repository

No model file is stored in this repository or packed into the built app. On first use each one is downloaded
from its author's own release, checked against a fixed SHA-256 (`steadyframe/models.py`), and kept on the
user's computer. Their licences apply to that copy:

| Model | Use | Licence | Downloaded from |
|---|---|---|---|
| RIFE v4.26 (Practical-RIFE, by hzwer) | new in-between frames | MIT (`licenses/Practical-RIFE-LICENSE.txt`) | https://github.com/hzwer/Practical-RIFE (Google Drive link in its README) |
| 2xNomosUni_span_multijpg, 4xNomosUni_span_multijpg (by Philip Hofmann) | AI upscale (SPAN) | CC BY 4.0 | https://github.com/Phhofm/models |
| 4xNomos2_realplksr_dysample (by Philip Hofmann) | AI upscale (Nomos2) | CC BY 4.0 | https://github.com/Phhofm/models |

## Code

| Component | Where | Licence / origin |
|---|---|---|
| RIFE 4.25/4.26 network layout | `steadyframe/rife.py` | laid out to load the Practical-RIFE weights; Practical-RIFE is MIT (`licenses/Practical-RIFE-LICENSE.txt`) |
| SPAN network (Wan et al., 2024) | `steadyframe/sr_archs.py` | re-implemented from the paper — https://github.com/hongyuanyu/SPAN |
| RealPLKSR + DySample (Lee et al. 2024; Liu et al. 2023) | `steadyframe/sr_archs.py` | re-implemented from the papers — https://github.com/dslisleedh/PLKSR · https://github.com/tiny-smart/dysample |
| Everything else | | MIT (`LICENSE`) |

## FFmpeg

Steadyframe runs FFmpeg as a separate program (it is not linked into Steadyframe's code). From source it uses the
FFmpeg on your PATH, or a static build fetched by the `static-ffmpeg` package
(https://github.com/zackees/ffmpeg_bins). The app built by `package.py` includes that FFmpeg build, which is
licensed under the GPL (`licenses/FFmpeg-LICENSE.txt`). If you share the built app, also point people to
FFmpeg's source: https://ffmpeg.org/download.html
