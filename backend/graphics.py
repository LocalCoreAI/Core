"""What really lies in the memory of the graphics card, as Windows counts it for the Task Manager.

An engine only knows what it asked for. Windows may have put part of that into system memory, where the card reads it far slower."""
import ctypes as c
import os
import re
from dataclasses import dataclass

MIB = 1 << 20


@dataclass(frozen=True)
class Use:
    total: int           # of the card, in MiB, like all of these
    taken: int           # by every program
    own: int             # by the engine, on the card
    outside: int = 0     # by the engine, in system memory

    @property
    def free(self) -> int:
        return max(0, self.total - self.taken)


class _Value(c.Structure):
    _fields_ = [("status", c.c_uint32), ("number", c.c_int64)]


class _Item(c.Structure):
    _fields_ = [("name", c.c_wchar_p), ("value", _Value)]


def counters(*paths: str) -> list[dict[str, int]]:
    """Every instance of each counter with its value. Empty where Windows has no such counter."""
    pdh, query = c.WinDLL("pdh"), c.c_void_p()
    if pdh.PdhOpenQueryW(None, None, c.byref(query)):
        return [{} for _ in paths]
    try:
        handles = []
        for path in paths:
            handle = c.c_void_p()
            handles.append(None if pdh.PdhAddEnglishCounterW(query, path, None, c.byref(handle)) else handle)
        pdh.PdhCollectQueryData(query)
        found = []
        for handle in handles:
            size, count, rows = c.c_uint32(0), c.c_uint32(0), {}
            if handle is not None:
                pdh.PdhGetFormattedCounterArrayW(handle, 0x400, c.byref(size), c.byref(count), None)
                if size.value:
                    room = c.create_string_buffer(size.value)
                    if not pdh.PdhGetFormattedCounterArrayW(handle, 0x400, c.byref(size), c.byref(count), room):
                        items = c.cast(room, c.POINTER(_Item))
                        rows = {items[i].name.lower(): items[i].value.number for i in range(count.value) if items[i].value.status in (0, 1)}
            found.append(rows)
        return found
    finally:
        pdh.PdhCloseQuery(query)


def use(pid: int) -> Use | None:
    """The card on which this process has the most, and what it holds there."""
    if os.name != "nt" or not pid:
        return None
    from .starter import graphics
    try:
        own, cards, outside = counters(rf"\GPU Process Memory(pid_{pid}_*)\Dedicated Usage", r"\GPU Adapter Memory(*)\Dedicated Usage",
                                       rf"\GPU Process Memory(pid_{pid}_*)\Shared Usage")
    except (OSError, AttributeError):
        return None
    if not own:
        return None
    name, most = max(own.items(), key=lambda item: item[1])
    card = re.search(r"luid_\w+", name)
    total, taken = round(graphics() * 1024), cards.get(card[0]) if card else None
    return Use(total, taken // MIB, most // MIB, outside.get(name, 0) // MIB) if total and taken else None


def taken() -> int:
    """MiB in use on all cards together. Shows whether a program that just ended has given its memory back."""
    if os.name != "nt":
        return 0
    try:
        return sum(counters(r"\GPU Adapter Memory(*)\Dedicated Usage")[0].values()) // MIB
    except (OSError, AttributeError):
        return 0
