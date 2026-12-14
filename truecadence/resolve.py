"""Installs the DaVinci Resolve script (Workspace > Scripts > TrueCadence), pointed at this copy of TrueCadence."""
import os
import sys
from pathlib import Path


def scripts_dir() -> Path:
    """Resolve's per-user folder for Edit page scripts."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "Blackmagic Design/DaVinci Resolve/Support"
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support/Blackmagic Design/DaVinci Resolve"
    else:
        base = Path.home() / ".local/share/DaVinciResolve"
    return base / "Fusion/Scripts/Edit"


def command() -> tuple[str, str]:
    """(program to check exists, shell command that runs TrueCadence's command line)."""
    q = (lambda p: f'"{p}"') if sys.platform == "win32" else (lambda p: "'" + str(p).replace("'", "'\\''") + "'")
    exe = Path(sys.executable).absolute()  # not resolve(): a venv python is a link to the base python
    if getattr(sys, "frozen", False):  # packaged app: the app itself runs as the command line when given arguments
        return str(exe), q(exe)
    gui = Path(__file__).resolve().parent.parent / "run_gui.py"
    return str(exe), f"{q(exe)} {q(gui)}"


def lua_string(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def install() -> Path:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    text = (root / "resolve" / "TrueCadence.lua").read_text(encoding="utf-8")
    exe, cmd = command()
    text = (text.replace("__TRUECADENCE_CLI__", lua_string(exe)).replace("__TRUECADENCE_ENGINE__", "open")
            .replace("__TRUECADENCE_CMD__", lua_string(cmd)))
    d = scripts_dir()
    d.mkdir(parents=True, exist_ok=True)
    out = d / "TrueCadence.lua"
    out.write_text(text, encoding="utf-8")
    return out
