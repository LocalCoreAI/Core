"""Keys and sign-ins for services on the internet. Encrypted for this Windows account, never logged, exported or shown again."""
import json
import os
from pathlib import Path

ENTROPY = b"Core cloud sign-ins v1"


def _protect(data: bytes, open_it: bool) -> bytes:
    """DPAPI: only the same Windows account on this PC can read the result."""
    import ctypes as c
    from ctypes import wintypes as w

    class Blob(c.Structure):
        _fields_ = [("size", w.DWORD), ("data", c.POINTER(c.c_char))]

    def blob(raw):
        return Blob(len(raw), c.cast(c.create_string_buffer(raw, len(raw)), c.POINTER(c.c_char)))
    crypt, kernel = c.WinDLL("crypt32", use_last_error=True), c.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [c.c_void_p]
    source, salt, out = blob(data), blob(ENTROPY), Blob()
    call = crypt.CryptUnprotectData if open_it else crypt.CryptProtectData
    # 1: never show a window
    if not call(c.byref(source), None, c.byref(salt), None, None, 1, c.byref(out)):
        raise OSError(c.get_last_error(), "Windows could not protect the sign-in.")
    try:
        return c.string_at(out.data, out.size)
    finally:
        kernel.LocalFree(out.data)


class Vault:
    def __init__(self, folder: Path):
        self.path = Path(folder)/"cloud.bin"

    def read(self) -> dict:
        try:
            raw = self.path.read_bytes()
            found = json.loads(_protect(raw, True) if os.name == "nt" else raw)
        except (OSError, ValueError):
            return {}        # from another account or damaged: sign in again
        return found if isinstance(found, dict) else {}

    def write(self, value: dict):
        raw = json.dumps(value).encode()
        if os.name == "nt":
            raw = _protect(raw, False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.path.with_suffix(".new")
        # Elsewhere the file is plain and only its owner can open it.
        with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600), "wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        os.replace(fresh, self.path)

    def update(self, **values):
        self.write({**self.read(), **values})
