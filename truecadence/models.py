"""Where the AI models come from, where they are kept, and how they are fetched.

No model file is part of this repository. Each one is downloaded from its author's own release on first use,
checked against the SHA-256 below, and kept in the models folder:
  - running from source: ./models next to the scripts
  - packaged app: ~/Library/Application Support/TrueCadence/models (macOS), %LOCALAPPDATA%/TrueCadence/models (Windows)
  - or wherever TRUECADENCE_MODELS points.
"""
import hashlib
import io
import os
import shutil
import ssl
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import certifi


@dataclass(frozen=True)
class Model:
    file: str          # name in the models folder
    url: str
    sha256: str        # of the downloaded file (the zip, for RIFE)
    size_mb: float
    what: str
    license: str
    member: str = ""   # file to take out of a zip download
    member_sha256: str = ""


MODELS = {
    "rife": Model("rife4.26.pkl",
                  "https://drive.usercontent.google.com/download?id=1gViYvvQrtETBgU1w8axZSsr7YUuw31uy&export=download&confirm=t",
                  "c2452dd2b244947d4be580156bbead60d6b72af5736860f7d6b3f99648c9c4cc", 21.8,
                  "RIFE v4.26 (new in-between frames), Practical-RIFE by hzwer", "MIT",
                  member="train_log/flownet.pkl",
                  member_sha256="45c7f74156704769dc9f85cfcaf8552e1e926f9399dcfa3a553dee88fac6f53f"),
    "span2": Model("2xNomosUni_span_multijpg.safetensors",
                   "https://github.com/Phhofm/models/releases/download/2xNomosUni_span_multijpg/2xNomosUni_span_multijpg.safetensors",
                   "bee2a9c082f2b8f6e7f5db504b36593c24a1a959511f587114c399ca58b9c92c", 4.3,
                   "SPAN 2x upscaler, by Philip Hofmann", "CC BY 4.0"),
    "span4": Model("4xNomosUni_span_multijpg.safetensors",
                   "https://github.com/Phhofm/models/releases/download/4xNomosUni_span_multijpg/4xNomosUni_span_multijpg.safetensors",
                   "3bedff643a1ba51b12e0174ebca62649a930ae3e7b0868be9706d8659d4d32a2", 4.3,
                   "SPAN 4x upscaler, by Philip Hofmann", "CC BY 4.0"),
    "nomos4": Model("4xNomos2_realplksr_dysample.pth",
                    "https://github.com/Phhofm/models/releases/download/4xNomos2_realplksr_dysample/4xNomos2_realplksr_dysample.pth",
                    "96c8476ed2c42107628d10562b32ae89e7be3c2f7a53d29504823e9bafe8121d", 28.3,
                    "Nomos2 4x upscaler (RealPLKSR + DySample), by Philip Hofmann", "CC BY 4.0"),
}

# Which models each job needs.
NEEDED = {"interpolate": ["rife"], "span": ["span2", "span4"], "nomos": ["nomos4"]}


def app_dir() -> Path:
    """Per-user folder for the packaged app."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "TrueCadence"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/TrueCadence"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "truecadence"


def models_dir() -> Path:
    if os.environ.get("TRUECADENCE_MODELS"):
        d = Path(os.environ["TRUECADENCE_MODELS"])
    elif getattr(sys, "frozen", False):
        d = app_dir() / "models"
    else:
        d = Path(__file__).resolve().parent.parent / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def path(key: str) -> Path:
    return models_dir() / MODELS[key].file


def missing(keys=None) -> list:
    return [k for k in (keys or MODELS) if not path(k).exists()]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def download(key: str, progress=lambda done, total: None) -> Path:
    """Fetch one model, check its checksum, keep it. Raises on a mismatch (nothing is kept then)."""
    m = MODELS[key]
    dest = path(key)
    if dest.exists():
        return dest
    req = urllib.request.Request(m.url, headers={"User-Agent": "truecadence-model-fetch"})
    buf = io.BytesIO()
    # Python from python.org, and an app built with it, cannot see the Mac's certificates: bring our own as well.
    tls = ssl.create_default_context()
    tls.load_verify_locations(certifi.where())
    with urllib.request.urlopen(req, timeout=60, context=tls) as r:
        total = int(r.headers.get("Content-Length") or 0) or int(m.size_mb * 1e6)
        while chunk := r.read(1 << 20):
            buf.write(chunk)
            progress(buf.tell(), total)
    data = buf.getvalue()
    if _sha(data) != m.sha256:
        raise RuntimeError(f"{m.file}: download does not match its checksum (got {len(data)} bytes). "
                           f"The source may have changed or the download was blocked; try again later.")
    if m.member:
        # Only the weights file is taken out of the zip; nothing else in it is extracted or run.
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            data = z.read(m.member)
        if _sha(data) != m.member_sha256:
            raise RuntimeError(f"{m.member} inside the download does not match its checksum.")
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dest


def download_all(keys=None, log=print):
    for k in missing(keys):
        m = MODELS[k]
        log(f"Downloading {m.what} ({m.size_mb:.0f} MB, {m.license}) ...")
        download(k, lambda d, t: None)
        log(f"  ok: {path(k)}")


def ffmpeg_paths():
    """ffmpeg/ffprobe: bundled with the packaged app, on PATH, else the static build fetched by static-ffmpeg."""
    exe = ".exe" if sys.platform == "win32" else ""
    bundled = Path(getattr(sys, "_MEIPASS", "")) / "ffmpeg"
    if getattr(sys, "frozen", False) and (bundled / f"ffmpeg{exe}").exists():
        return str(bundled / f"ffmpeg{exe}"), str(bundled / f"ffprobe{exe}")
    ff, fp = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if ff and fp:
        return ff, fp
    try:
        import static_ffmpeg.run as sr
        return sr.get_or_fetch_platform_executables_else_raise()
    except Exception as e:  # pragma: no cover - depends on the machine
        raise RuntimeError("ffmpeg not found. Run `python fetch.py`, or install ffmpeg and put it on PATH.") from e
