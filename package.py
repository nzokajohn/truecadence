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

from fetch import no_window

ROOT = Path(__file__).resolve().parent
PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SEP = ";" if os.name == "nt" else ":"

VERSION = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=(1, 0, 0, 0), prodvers=(1, 0, 0, 0), mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0,
                    date=(0, 0)),
  kids=[StringFileInfo([StringTable("040904B0", [
          StringStruct("CompanyName", "www.nzokajohn.com"), StringStruct("FileDescription", "TrueCadence"),
          StringStruct("Comments", "Vibe coded by www.nzokajohn.com"), StringStruct("FileVersion", "1.0"),
          StringStruct("ProductName", "TrueCadence"), StringStruct("ProductVersion", "1.0")])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])])])
"""


def main():
    if not PY.exists():
        sys.exit("Run `python fetch.py --no-models` first.")
    if no_window():
        sys.exit(no_window())
    subprocess.check_call([PY, "-m", "pip", "install", "pyinstaller"])
    # Always the self-contained static FFmpeg build (a system one, e.g. Homebrew's, needs libraries the app won't have).
    *_, ff, fp = subprocess.check_output(
        [PY, "-c", "import static_ffmpeg.run as r; print(*r.get_or_fetch_platform_executables_else_raise(), sep='\\n')"],
        cwd=ROOT, text=True).splitlines()
    args = [PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "TrueCadence",
            "--add-binary", f"{ff}{SEP}ffmpeg", "--add-binary", f"{fp}{SEP}ffmpeg",
            "--add-data", f"{ROOT / 'LICENSE'}{SEP}.", "--add-data", f"{ROOT / 'NOTICE.md'}{SEP}.",
            "--add-data", f"{ROOT / 'licenses'}{SEP}licenses", "--add-data", f"{ROOT / 'resolve'}{SEP}resolve",
            "--add-data", f"{ROOT / 'assets'}{SEP}assets", "--exclude-module", "static_ffmpeg", "--collect-all", "tkinterdnd2",
            "--icon", str(ROOT / "assets" / ("icon.icns" if sys.platform == "darwin" else "icon.ico")),
            "--osx-bundle-identifier", "org.truecadence.app", str(ROOT / "run_gui.py")]
    if os.name == "nt":  # shown under Properties > Details of the .exe
        (ROOT / "build").mkdir(exist_ok=True)
        (ROOT / "build" / "version.txt").write_text(VERSION)
        args[3:3] = ["--version-file", str(ROOT / "build" / "version.txt")]
    subprocess.check_call(list(map(str, args)), cwd=ROOT)
    out = ROOT / "dist" / ("TrueCadence.app" if sys.platform == "darwin" else "TrueCadence")
    print(f"\nBuilt {out}")
    if sys.platform == "darwin":
        print("Not signed: on another Mac, right-click > Open the first time (or sign it with your Developer ID).")


if __name__ == "__main__":
    main()
