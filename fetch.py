"""Set up Steadyframe after cloning: a private Python environment (.venv), its packages, FFmpeg and the AI models.

    python fetch.py              everything
    python fetch.py --no-models  packages only (models then download on first use)

Uses only the standard library, so it runs on any Python 3.10+ on macOS, Windows or Linux.
"""
import argparse
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args):
    print("+", " ".join(map(str, args)))
    subprocess.check_call(list(map(str, args)), cwd=ROOT)


def torch_index(cuda=False):
    """PyTorch wheels: CUDA build when an NVIDIA GPU is present or --cuda is given (Windows/Linux; it still runs on
    the CPU without one); the default build otherwise (on macOS it includes Apple GPU support)."""
    if sys.platform != "darwin" and (cuda or shutil.which("nvidia-smi")):
        return ["--index-url", "https://download.pytorch.org/whl/cu128"]
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-models", action="store_true", help="skip the model download")
    ap.add_argument("--cuda", action="store_true", help="install the NVIDIA build of PyTorch even without a GPU here "
                                                        "(for building an app to share)")
    a = ap.parse_args()
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer is needed.")
    if not PY.exists():
        print(f"Creating {VENV}")
        venv.create(VENV, with_pip=True)
    run(PY, "-m", "pip", "install", "--upgrade", "pip")
    run(PY, "-m", "pip", "install", "torch", *torch_index(a.cuda))
    run(PY, "-m", "pip", "install", "-r", ROOT / "requirements.txt")
    # FFmpeg: use the one on PATH if there is one, else fetch a static build now (not on first render).
    run(PY, "-c", "from steadyframe.models import ffmpeg_paths; print('ffmpeg:', ffmpeg_paths()[0])")
    if not a.no_models:
        run(PY, "-c", "from steadyframe import models; models.download_all(); print('models:', models.models_dir())")
    run(PY, "-m", "steadyframe", "--selftest")
    print(f"\nDone. Start the app with:\n  {PY.relative_to(ROOT)} run_gui.py\n"
          f"or from the command line:\n  {PY.relative_to(ROOT)} -m steadyframe clip.mp4 --fps 50")


if __name__ == "__main__":
    main()
