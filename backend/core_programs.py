"""Programs that keep running while Core goes on working, such as a development server.

They belong to one Core chat and outlive a single reply. They end when Core or the user stops them, when the chat is deleted and when
Core closes, also after a crash: Windows ends everything in a job together with the process that holds it."""
import asyncio
import codecs
import ctypes
import os
import signal
from contextlib import suppress
from dataclasses import dataclass, field
from time import monotonic

from . import system
from .contracts import AppError

MOST = 4                # running programs in one chat
KEPT = 12               # programs that are remembered, with the ended ones
FIRST_LOOK = 2.5        # seconds in which a program that cannot start shows it
OUTPUT = 60_000         # newest characters that are kept of each


class Cage:
    """Holds a program with everything it starts."""
    def __init__(self, process):
        self.process, self.job = process, None
        if not system.WINDOWS:
            return
        api = self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.restype = api.OpenProcess.restype = ctypes.c_void_p
        limits = ctypes.create_string_buffer(144)
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000       # ends with its last handle
        job = ctypes.c_void_p(api.CreateJobObjectW(None, None))
        handle = ctypes.c_void_p(api.OpenProcess(0x0101, False, process.pid))
        if job and handle and api.SetInformationJobObject(job, 9, limits, 144) and api.AssignProcessToJobObject(job, handle):
            self.job = job
        elif job:
            api.CloseHandle(job)
        if handle:
            api.CloseHandle(handle)

    def end(self):
        if self.job:
            self.api.TerminateJobObject(self.job, 1)
            self.api.CloseHandle(self.job)
            self.job = None
        elif not system.WINDOWS:
            with suppress(OSError):
                os.killpg(self.process.pid, signal.SIGKILL)


@dataclass
class Program:
    number: int
    command: str
    folder: str
    process: asyncio.subprocess.Process
    cage: Cage
    started: float = field(default_factory=monotonic)
    text: str = ""
    lost: int = 0           # characters that are gone from the beginning of `text`
    told: int = 0           # characters that the model has seen, counted from the very first
    ended: float | None = None
    stopped: bool = False
    fresh: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self.process.returncode is None and not self.stopped

    @property
    def seconds(self) -> float:
        return round((self.ended or monotonic()) - self.started, 1)

    def add(self, piece: str):
        self.text += piece
        if len(self.text) > OUTPUT * 2:
            self.lost += len(self.text) - OUTPUT
            self.text = self.text[-OUTPUT:]
        self.fresh.set()

    def news(self) -> str:
        """Output since the last time the model looked."""
        start = max(0, self.told - self.lost)
        missed = max(0, self.lost - self.told)
        self.told = self.lost + len(self.text)
        return (f"… {missed} characters left out …\n" if missed else "") + self.text[start:]

    async def follow(self):
        async def listen(stream):
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while chunk := await stream.read(65536):
                self.add(decoder.decode(chunk))
        readers = [asyncio.create_task(listen(stream)) for stream in (self.process.stdout, self.process.stderr)]
        try:
            await self.process.wait()
            await asyncio.wait(readers, timeout=1.5)
        finally:
            self.ended = monotonic()
            for reader in readers:
                reader.cancel()
            await asyncio.gather(*readers, return_exceptions=True)
            self.cage.end()
            self.fresh.set()

    async def news_within(self, seconds: float):
        """Waits for new output, but not longer than that and not after the end."""
        end = monotonic() + seconds
        while self.running and self.told >= self.lost + len(self.text) and (left := end - monotonic()) > 0:
            self.fresh.clear()
            with suppress(TimeoutError):
                await asyncio.wait_for(self.fresh.wait(), left)

    async def stop(self):
        self.stopped = self.stopped or self.process.returncode is None
        self.cage.end()
        with suppress(ProcessLookupError, OSError):
            self.process.kill()
        if self.task:
            with suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(self.task), 5)


class Programs:
    """The programs of one chat."""
    def __init__(self):
        self.all: dict[int, Program] = {}
        self.last = 0

    def running(self) -> list[Program]:
        return [program for program in self.all.values() if program.running]

    def find(self, number: int) -> Program | None:
        return self.all.get(number)

    def room(self) -> bool:
        return len(self.running()) < MOST

    async def start(self, launch, command: str, folder: str) -> Program:
        """`launch` starts the process. The first seconds are awaited, because most mistakes show at once."""
        process = await launch()
        self.last += 1
        program = self.all[self.last] = Program(self.last, command, folder, process, Cage(process))
        program.task = asyncio.create_task(program.follow(), name=f"program:{self.last}")
        for number in [number for number, old in self.all.items() if not old.running][:max(0, len(self.all) - KEPT)]:
            del self.all[number]
        with suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(program.task), FIRST_LOOK)
        return program

    async def stop(self):
        await asyncio.gather(*(program.stop() for program in self.running()), return_exceptions=True)

    def listed(self, clean=lambda text: text) -> list[dict]:
        return [{"number": program.number, "command": clean(program.command), "running": program.running, "exit_code": program.process.returncode if not program.stopped else None,
                 "stopped": program.stopped, "seconds": program.seconds, "output": clean(program.text[-4000:])} for program in self.all.values()]


class Shelf:
    """The programs of all chats, as long as Core runs."""
    def __init__(self):
        self.chats: dict[str, Programs] = {}

    def of(self, chat: str) -> Programs:
        return self.chats.setdefault(chat, Programs())

    def get(self, chat: str, number: int) -> Program:
        program = self.chats[chat].find(number) if chat in self.chats else None
        if program is None:
            raise AppError("This program is no longer known.", 404)
        return program

    async def forget(self, chat: str):
        if programs := self.chats.pop(chat, None):
            await programs.stop()

    async def close(self):
        await asyncio.gather(*(self.forget(chat) for chat in list(self.chats)), return_exceptions=True)
