"""What Core's helper processes use, and whether there is room for another one.

The language model belongs to the engine and keeps the graphics card to itself. Helpers run on the processor, start when
they are needed, and stop when they have been idle for a while."""
import ctypes as c
import os
import subprocess
import time

GB = 1 << 30


class _Memory(c.Structure):
    _fields_ = [("size", c.c_uint32), ("load", c.c_uint32)] + [(name, c.c_uint64) for name in (
        "total", "available", "page_total", "page_available", "virtual_total", "virtual_available", "extended")]


def memory() -> tuple[int, int]:
    """Installed and free system memory in bytes. Zeros where it cannot be read."""
    if os.name != "nt":
        return 0, 0
    state = _Memory(size=c.sizeof(_Memory))
    return (state.total, state.available) if c.windll.kernel32.GlobalMemoryStatusEx(c.byref(state)) else (0, 0)


def used(pid: int | None) -> int:
    """Private memory of one process in bytes."""
    if not pid:
        return 0
    if os.name != "nt":
        # What it holds in memory now, in units of 1024 bytes.
        try:
            shown = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=3).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return 0
        return int(shown) * 1024 if shown.isdigit() else 0
    kernel = c.WinDLL("kernel32")
    kernel.OpenProcess.restype = c.c_void_p
    handle = c.c_void_p(kernel.OpenProcess(0x1000 | 0x10, False, pid))
    if not handle:
        return 0
    try:
        counters = (c.c_size_t * 10)()
        c.cast(counters, c.POINTER(c.c_uint32))[0] = c.sizeof(counters)
        return counters[9] if kernel.K32GetProcessMemoryInfo(handle, counters, c.sizeof(counters)) else 0
    finally:
        kernel.CloseHandle(handle)


class Part:
    """One helper. `limit` is how long it may sit idle before it stops."""

    def __init__(self, name: str, purpose: str, needs: int, limit: float = 300):
        self.name, self.purpose, self.needs, self.limit = name, purpose, needs, limit
        self.touched = time.monotonic()

    def running(self) -> bool:
        return False

    def busy(self) -> bool:
        return False

    def pid(self) -> int | None:
        return None

    async def release(self):
        pass

    def touch(self):
        self.touched = time.monotonic()

    def shortage(self) -> str | None:
        """Why this part should not start now."""
        total, free = memory()
        if total and free < self.needs + GB:
            return f"There is not enough free memory for this. It needs about {self.needs / GB:.1f} GB and {free / GB:.1f} GB is free. Close another program, then try again."
        return None


class Resources:
    def __init__(self):
        self.parts: list[Part] = []

    def add(self, part: Part):
        self.parts.append(part)
        return part

    async def sweep(self):
        """Stop parts that have been idle for too long, or right away when memory runs out."""
        total, free = memory()
        tight = bool(total) and free < 1.5 * GB
        for part in self.parts:
            if part.running() and not part.busy() and (tight or time.monotonic() - part.touched > part.limit):
                await part.release()

    async def close(self):
        for part in self.parts:
            if part.running():
                await part.release()

    def report(self) -> dict:
        total, free = memory()
        return dict(memory_total=total, memory_free=free, parts=[dict(
            name=part.name, purpose=part.purpose, running=part.running(), busy=part.busy(), device="Processor", memory=used(part.pid())) for part in self.parts])
