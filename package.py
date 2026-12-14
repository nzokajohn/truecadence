"""Build a double-clickable app for the computer this runs on (PyInstaller cannot cross-build):

    macOS   -> dist/TrueCadence.app
    Windows -> dist/TrueCadence/TrueCadence.exe   (zip the folder to share it)

Run `python fetch.py --no-models` first. The AI models are NOT put in the app: it downloads them on first use
into the user's own folder (see truecadence/models.py). FFmpeg is bundled, with its licence notice.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SEP = ";" if os.name == "nt" else ":"


def main():
    if not PY.exists():
        sys.exit("Run `python fetch.py --no-models` first.")
    subprocess.check_call([PY, "-m", "pip", "install", "pyinstaller"])
    # Always the self-contained static FFmpeg build (a system one, e.g. Homebrew's, needs libraries the app won't have).
    *_, ff, fp = subprocess.check_output(
        [PY, "-c", "import static_ffmpeg.run as r; print(*r.get_or_fetch_platform_executables_else_raise(), sep='\\n')"],
        cwd=ROOT, text=True).splitlines()
    args = [PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "TrueCadence",
            "--add-binary", f"{ff}{SEP}ffmpeg", "--add-binary", f"{fp}{SEP}ffmpeg",
            "--add-data", f"{ROOT / 'LICENSE'}{SEP}.", "--add-data", f"{ROOT / 'NOTICE.md'}{SEP}.",
            "--add-data", f"{ROOT / 'licenses'}{SEP}licenses", "--add-data", f"{ROOT / 'resolve'}{SEP}resolve",
            "--exclude-module", "static_ffmpeg",
            "--osx-bundle-identifier", "org.truecadence.app", str(ROOT / "run_gui.py")]
    subprocess.check_call(list(map(str, args)), cwd=ROOT)
    out = ROOT / "dist" / ("TrueCadence.app" if sys.platform == "darwin" else "TrueCadence")
    print(f"\nBuilt {out}")
    if sys.platform == "darwin":
        print("Not signed: on another Mac, right-click > Open the first time (or sign it with your Developer ID).")


if __name__ == "__main__":
    main()
