"""What differs between Windows, macOS and Linux, in one place. Windows is the system that Core is made and tested on."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

WINDOWS = os.name == "nt"
# Starts a helper without a window. Other systems refuse any value but 0.
QUIET = 0x08000000 if WINDOWS else 0
NAME = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, "Linux")
SHELL = "PowerShell" if WINDOWS else "shell (bash)"


def profile() -> Path:
    """Where chats, settings and memories are kept."""
    if chosen := os.environ.get("CORE_DATA"):
        return Path(chosen)
    if WINDOWS:
        return Path(os.environ["LOCALAPPDATA"]) / "Core"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Core"
    base = os.environ.get("XDG_DATA_HOME", "")
    return (Path(base) if os.path.isabs(base) else Path.home() / ".local/share") / "Core"


def temporary() -> Path:
    return Path(os.environ.get("TEMP") or tempfile.gettempdir()).resolve()


def linkless() -> bool:
    """Whether Windows keeps Core from following folder links. A program inherits this from an installer that opened it."""
    if not WINDOWS:
        return False
    import ctypes
    kernel, flags = ctypes.WinDLL("kernel32"), ctypes.c_uint32()
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    return bool(kernel.GetProcessMitigationPolicy(ctypes.c_void_p(kernel.GetCurrentProcess()), 16, ctypes.byref(flags), 4) and flags.value & 1)


def hold(file) -> bool:
    """Keeps a second Core from opening the same profile. The system lets go when Core ends, also after a crash."""
    try:
        if WINDOWS:
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def alone(listener):
    """No other program may listen on the same port. Elsewhere that is already the rule."""
    if WINDOWS:
        import socket
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)


def light() -> str | None:
    """Whether the person uses a light theme: "1", "0" or unknown."""
    if WINDOWS:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as prefs:
                return str(winreg.QueryValueEx(prefs, "AppsUseLightTheme")[0])
        except OSError:
            return None
    import subprocess
    try:
        if sys.platform == "darwin":
            found = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, timeout=3)
            return "0" if b"Dark" in found.stdout else "1"
        if tool := shutil.which("gsettings"):
            found = subprocess.run([tool, "get", "org.gnome.desktop.interface", "color-scheme"], capture_output=True, timeout=3)
            return None if found.returncode else "0" if b"dark" in found.stdout else "1"
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def tell(text: str, serious=False):
    """A message for a problem that comes before there is a window."""
    if WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Core", 16 if serious else 48)
    else:
        print(f"Core: {text}", file=sys.stderr)


def window(root: Path) -> Path:
    """The app itself, next to this service or freshly built."""
    if WINDOWS:
        return root / "Core.exe"
    places = root / "core-desktop", root / "target/release/core-desktop"
    return next((place for place in places if place.is_file()), places[-1])
