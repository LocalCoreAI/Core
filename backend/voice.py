"""Core's own voice: reads replies aloud, sentence by sentence while they are written. Everything stays on this PC."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Annotated

from pydantic import Field

from .contracts import AppError, Contract
from .system import QUIET
from .own_engine import leash
from .resources import Part

SPOKEN = ("The user is talking with you by voice and hears your answer. Answer the way a person talks: one to three short sentences, the point first. "
          "No lists, headings, tables, links, emojis or code, unless the user asks for them. What you hear can be misheard, so go by what makes sense.")
KINDS = ("SOFTWARE\\Microsoft\\Speech\\Voices\\Tokens", "SOFTWARE\\Microsoft\\Speech_OneCore\\Voices\\Tokens")
END = re.compile(r"(?<=[.!?…:])[\"”’)\]]*\s+|\n+")
SHORTENED = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|St|vs|etc|e\.g|i\.e|No|approx)\.$|\b[A-Z]\.$|^\W*\d+\.$", re.I)


class Wish(Contract):
    voice: Annotated[str, Field(max_length=300)] = ""
    rate: Annotated[int, Field(ge=-5, le=8)] = 1


class Say(Contract):
    text: Annotated[str, Field(min_length=1, max_length=200_000)]


def voices() -> list[dict]:
    if os.name != "nt":
        return [dict(id="", name="System voice")] if program() else []
    import winreg
    out, seen = [], set()
    for root in KINDS:
        with suppress(OSError), winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as folder:
            for index in range(winreg.QueryInfoKey(folder)[0]):
                key = winreg.EnumKey(folder, index)
                with suppress(OSError), winreg.OpenKey(folder, key) as item:
                    name = re.sub(r"^Microsoft | Desktop\b", "", winreg.QueryValueEx(item, "")[0])
                    if name not in seen:
                        seen.add(name)
                        out.append(dict(id=f"HKEY_LOCAL_MACHINE\\{root}\\{key}", name=name))
    return out


def program() -> list[str] | None:
    """Other systems bring a program that speaks."""
    for name, extra in (("say", []), ("spd-say", ["--wait"]), ("espeak-ng", []), ("espeak", [])):
        if found := shutil.which(name):
            return [found, *extra]
    return None


def speakable(text: str) -> str:
    """How a person would read it out: words without marks, and no code."""
    text = re.sub(r"```.*?(?:```|$)", " The code is in the chat. ", text, flags=re.S)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"!?\[([^\[\]]{0,500})\]\([^()\n]{0,2000}\)", r"\1", text)
    text = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", text)
    text = re.sub(r"https?://(?:www\.)?([^/\s)]+)\S*", r"\1", text)
    # The line below the head of a table holds nothing but marks.
    text = "\n".join(line for line in text.split("\n") if "|" not in line or line.strip(" |:-"))
    text = re.sub(r" ?\| ?", ", ", text)
    text = re.sub(r"^ ?(?:#{1,6}|>|[-*+•]) ", "", text, flags=re.M)
    text = re.sub(r"(?<=\d) ?[*×] ?(?=\d)", " times ", text)
    text = re.sub(r"(\*\*|__|~~|`|\*)", "", text)
    text = re.sub(r"(?:,\s*){2,}", ", ", text)
    text = re.sub("[\U0001F000-\U0001FAFF\u2600-\u27BF\ufe0f\u200d]", "", text)
    return re.sub(r"[ \t]+", " ", text).strip(" ,\n")


class Sentences:
    """Cuts a growing answer into sentences as soon as each is complete."""
    def __init__(self):
        self.text = ""

    def add(self, more: str) -> list[str]:
        self.text += more
        out, start = [], 0
        for cut in END.finditer(self.text):
            piece = self.text[start:cut.start()]
            if self.text.count("```", 0, cut.start()) % 2 or SHORTENED.search(piece.rstrip()) and "\n" not in cut[0]:
                continue
            if said := speakable(piece):
                out.append(said)
            start = cut.end()
        if start and self.text.count("```", 0, start) % 2 == 0:
            self.text = self.text[start:]
        return out

    def rest(self) -> list[str]:
        said, self.text = speakable(self.text), ""
        return [said] if said else []


class Voice(Part):
    def __init__(self, store):
        super().__init__("Core's voice", "Reading replies aloud", 60_000_000)
        self.store, self.child, self.job, self.reader = store, None, None, None
        self.speaking, self.detail, self.muted = False, "", False
        self.lock = asyncio.Lock()
        self.target: Path | None = None        # a file instead of the loudspeaker, for tests
        self.queue: list[str] = []
        self.task = None

    def settings(self) -> Wish:
        with self.store.connection() as db:
            row = db.execute("SELECT document FROM preferences WHERE name='voice'").fetchone()
        return Wish.model_validate_json(row[0]) if row else Wish()

    def save(self, value: Wish):
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('voice',?)", (value.model_dump_json(),))

    def running(self):
        return self.child is not None and self.child.returncode is None

    def busy(self):
        return self.speaking

    def pid(self):
        return self.child.pid if self.running() else None

    async def release(self):
        child, self.child, self.speaking = self.child, None, False
        if self.task:
            self.task.cancel()
        if child and child.returncode is None:
            child.kill()
            await child.wait()
        if self.job:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(self.job)
            self.job = None

    async def listen(self, child):
        while line := await child.stdout.readline():
            with suppress(ValueError):
                news = json.loads(line)
                if "speaking" in news:
                    self.speaking = news["speaking"]
                if "error" in news:
                    self.detail, self.speaking = news["error"], False
                self.touch()
        if child is self.child:
            self.speaking = False

    async def ensure(self):
        if self.running():
            return
        script = Path(__file__).with_name("voice_worker.py").resolve()
        self.child = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", str(script), *([str(self.target)] if self.target else []), cwd=script.parent,
            env={key: os.environ[key] for key in ("SystemRoot", "windir", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "ProgramFiles", "CommonProgramFiles") if key in os.environ},
            creationflags=QUIET, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        self.job = leash(self.child)
        self.detail = ""
        self.reader = asyncio.create_task(self.listen(self.child))
        wish = self.settings()
        await self.order(voice=wish.voice, rate=wish.rate)

    async def order(self, **order):
        self.child.stdin.write(json.dumps(order).encode() + b"\n")
        await self.child.stdin.drain()

    async def say(self, text: str):
        """Joins the queue. Core may already be speaking the sentence before."""
        if os.name != "nt":
            return self.elsewhere(text)
        async with self.lock:
            try:
                await self.ensure()
                self.speaking = True
                await self.order(say=text)
            except OSError:
                await self.release()
                raise AppError("Windows could not start its speech output.", 503) from None

    def elsewhere(self, text):
        self.queue.append(text)
        if self.task and not self.task.done():
            return
        command = program()
        if not command:
            raise AppError("No program for speech was found. Install speech-dispatcher or espeak-ng.", 503)

        async def run():
            self.speaking = True
            try:
                while self.queue:
                    self.child = await asyncio.create_subprocess_exec(*command, "--" if "say" != Path(command[0]).name else "", self.queue.pop(0), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    await self.child.wait()
            finally:
                self.speaking = False
        self.task = asyncio.create_task(run())

    async def stop(self):
        self.queue.clear()
        if os.name != "nt":
            return await self.release()
        async with self.lock:
            if self.running():
                with suppress(OSError):
                    await self.order(stop=True)
            self.speaking = False


class Reader:
    """Speaks one reply while it arrives. Trouble with the voice never disturbs the reply."""
    def __init__(self, voice: Voice):
        self.voice, self.cut, self.off = voice, Sentences(), False

    async def say(self, pieces):
        for piece in pieces:
            if self.off or self.voice.muted:
                return
            try:
                await self.voice.say(piece)
            except AppError:
                self.off = True

    async def event(self, event):
        if event.type == "answer_delta":
            await self.say(self.cut.add(event.text or ""))
        elif event.type == "answer_reset":
            self.cut = Sentences()
            await self.voice.stop()
        elif event.type == "generation_finished":
            await self.say(self.cut.rest())
        elif event.type in ("generation_cancelled", "generation_error"):
            await self.voice.stop()


def routes(app, voice: Voice):
    @app.get("/api/voice")
    async def look() -> dict:
        return dict(voices=await asyncio.to_thread(voices), speaking=voice.speaking, detail=voice.detail, **voice.settings().model_dump())

    @app.get("/api/voice/quiet")
    async def quiet() -> dict:
        """Answers when Core has finished speaking, so that listening can start again. After 25 seconds the app asks again."""
        for _ in range(250):
            if not voice.speaking:
                break
            await asyncio.sleep(.1)
        return dict(quiet=not voice.speaking)

    @app.put("/api/voice")
    async def change(wish: Wish) -> dict:
        voice.save(wish)
        await voice.release()        # the next sentence uses it
        return await look()

    @app.post("/api/voice/say", status_code=202)
    async def say(value: Say) -> dict:
        await voice.stop()
        voice.muted = False
        cut = Sentences()
        for piece in cut.add(value.text) + cut.rest():
            await voice.say(piece)
        return {}

    @app.post("/api/voice/stop", status_code=202)
    async def stop() -> dict:
        voice.muted = True
        await voice.stop()
        return {}
