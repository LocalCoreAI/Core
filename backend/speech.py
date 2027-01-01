"""Dictation and transcription on this PC. The recogniser runs in its own process and only while it is in use."""
import asyncio
import base64
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
from typing import Annotated

from fastapi import Request
from fastapi.responses import StreamingResponse
import httpx
from pydantic import Field

from .contracts import AppError, Contract
from .system import QUIET
from .network import offline
from .resources import GB, Part

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
WAV_LIMIT = 350_000_000
LIVE_LIMIT = 3 * 3600
TERMS = ("PolyStrata", "Qwen = quen, kwen, quinn", "ROCm = rock em, rock m, rok m", "HIP", "GGUF", "IQ4_XS", "MTP", "VRAM = v ram", "llama.cpp = llama cpp, llama dot cpp",
         "Vulkan", "CUDA", "PyTorch", "GitHub", "WebSocket", "SQLite", "ValueError", "pytest")


class Pack:
    """One download: where it comes from, what it must be, and which files Core keeps from it."""

    def __init__(self, url, size, sha256, folder, files):
        self.url, self.size, self.sha256, self.folder, self.files = url, size, sha256, folder, files


# Chosen by benchmarks/speech.py on this kind of PC. The model is NVIDIA Parakeet TDT 0.6B v2 (CC-BY-4.0), for English.
PACKS = (
    Pack(RELEASES + "v2.0.4/sherpa-onnx-v2.0.4-win-x64-shared-MT-Release-no-tts.tar.bz2", 32_427_158,
         "156c0bc9d11c2e487988af145b1884e52b407930e4fbe5f0ff16fb65c7a639a8", "runtime",
         ("sherpa-onnx-c-api.dll", "onnxruntime.dll", "onnxruntime_providers_shared.dll")),
    Pack(RELEASES + "asr-models/silero_vad.onnx", 643_854, "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6", "vad", ("silero_vad.onnx",)),
    Pack(RELEASES + "asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2", 482_423_982,
         "32138e576b4f074155bb3c51f3a7c242c741948b5fce2c6e670cfbf43ccd4775", "model",
         ("encoder.int8.onnx", "encoder.int8.weights", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt", "bpe.vocab", "ort.config", "README.md")),
)


class SpeechSettings(Contract):
    device: Annotated[str, Field(max_length=200)] = ""
    vocabulary: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(default=list(TERMS), max_length=300)


class Speech(Part):
    def __init__(self, store):
        super().__init__("Speech recognition", "Dictation and audio files", int(1.1 * GB))
        self.store = store
        self.root = store.path.parent / "speech"
        self.child = None
        self.events: asyncio.Queue | None = None
        self.lock = asyncio.Lock()
        self.task = None
        self.done, self.detail = 0, ""
        self.recording = False
        self.known: list[str] | None = None
        self.names = lambda: []     # what spoken orders are likely to name

    # Preferences

    def settings(self) -> SpeechSettings:
        with self.store.connection() as db:
            row = db.execute("SELECT document FROM preferences WHERE name='speech'").fetchone()
        return SpeechSettings.model_validate_json(row[0]) if row else SpeechSettings()

    def save(self, value: SpeechSettings):
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO preferences VALUES('speech',?)", (value.model_dump_json(),))

    # Files

    def installed(self) -> bool:
        return all((self.root / pack.folder / name).is_file() for pack in PACKS for name in pack.files)

    def status(self) -> dict:
        state = "unsupported" if os.name != "nt" else "downloading" if self.task and not self.task.done() else "ready" if self.installed() else "missing"
        return dict(state=state, done=self.done, total=sum(pack.size for pack in PACKS), detail=self.detail, loaded=self.running(), recording=self.recording)

    def start_install(self):
        if self.status()["state"] != "missing":
            return
        if offline():
            raise AppError("Core is offline. Allow connections in Settings, then try again.", 409)
        need = sum(pack.size for pack in PACKS) * 3
        if shutil.disk_usage(self.store.path.parent).free < need:
            raise AppError(f"Free at least {need / GB:.1f} GB of disk space first.", 409)
        self.done, self.detail = 0, ""
        self.task = asyncio.create_task(self.install())

    async def install(self):
        self.root.mkdir(parents=True, exist_ok=True)
        part = self.root / "download.part"
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30), headers={"User-Agent": "Core/0.1 (Windows desktop app)"}) as client:
                for pack in PACKS:
                    if all((self.root / pack.folder / name).is_file() for name in pack.files):
                        self.done += pack.size
                        continue
                    digest, size = hashlib.sha256(), 0
                    async with client.stream("GET", pack.url) as response:
                        response.raise_for_status()
                        with part.open("wb") as target:
                            async for block in response.aiter_bytes(1 << 20):
                                size += len(block)
                                self.done += len(block)
                                if size > pack.size:
                                    raise ValueError("size")
                                digest.update(block)
                                await asyncio.to_thread(target.write, block)
                    if size != pack.size or digest.hexdigest() != pack.sha256:
                        raise ValueError("checksum")
                    await asyncio.to_thread(self.unpack, pack, part)
        except (httpx.HTTPError, OSError, tarfile.TarError, ValueError, EOFError) as error:
            self.detail = ("The download did not match its checksum, so it was removed. Try again." if isinstance(error, ValueError)
                           else "The download stopped. Check the connection and free disk space, then try again.")
        finally:
            part.unlink(missing_ok=True)

    def unpack(self, pack: Pack, source: Path):
        """Copy only the listed files out of the archive, by name. Paths inside it are never followed."""
        fresh = self.root / (pack.folder + ".new")
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        wanted = set(pack.files)
        if source.name.endswith(".part") and not pack.url.endswith(".bz2"):
            shutil.copyfile(source, fresh / pack.files[0])
            wanted.clear()
        else:
            with tarfile.open(source, "r|bz2") as archive:
                for member in archive:
                    name = member.name.rpartition("/")[2]
                    if member.isfile() and name in wanted:
                        with archive.extractfile(member) as data, (fresh / name).open("wb") as target:
                            shutil.copyfileobj(data, target, 1 << 20)
                        wanted.discard(name)
        if wanted:
            raise ValueError("contents")
        target = self.root / pack.folder
        shutil.rmtree(target, ignore_errors=True)
        fresh.replace(target)

    async def remove(self):
        if self.recording:
            raise AppError("Stop dictation first.", 409)
        if self.task and not self.task.done():
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        await self.release()
        await asyncio.to_thread(shutil.rmtree, self.root, True)

    # Process

    def running(self):
        return self.child is not None and self.child.returncode is None

    def busy(self):
        return self.lock.locked()

    def pid(self):
        return self.child.pid if self.running() else None

    async def release(self):
        child, self.child = self.child, None
        if child and child.returncode is None:
            child.kill()
            await child.wait()

    async def send(self, **command):
        self.child.stdin.write((json.dumps(command, ensure_ascii=False) + "\n").encode())
        await self.child.stdin.drain()

    async def ensure(self):
        """Start the recogniser unless it is running. The first start reads the model from disk and takes a few seconds."""
        if self.running():
            return
        if not self.installed():
            raise AppError("Speech recognition is not installed yet.", 409)
        if reason := self.shortage():
            raise AppError(reason, 507)
        script = Path(__file__).with_name("speech_worker.py").resolve()
        threads = max(2, min(4, (os.cpu_count() or 8) // 4))
        self.child = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", str(script), str(self.root / "runtime"), str(self.root / "model"), str(self.root / "vad" / "silero_vad.onnx"), str(threads),
            cwd=script.parent, env={key: os.environ[key] for key in ("SystemRoot", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA") if key in os.environ},
            creationflags=QUIET, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=1 << 22)
        first = await self.next(60)
        if first["event"] != "ready":
            await self.release()
            raise AppError(first.get("text") or "Speech recognition could not start.", 503)

    async def next(self, seconds: float) -> dict:
        try:
            line = await asyncio.wait_for(self.child.stdout.readline(), seconds)
            return json.loads(line)
        except (TimeoutError, ValueError):
            await self.release()
            return dict(event="error", text="Speech recognition stopped. Try again.", fatal=True)

    async def drain(self):
        """After a cancelled recording, read what is still on its way so that the next one starts clean."""
        await self.send(do="cancel")
        while (await self.next(20))["event"] not in ("cancelled", "final", "error"):
            pass

    async def record(self, live=False):
        """Events from the first word to the settled text. Live, it keeps listening from phrase to phrase."""
        if self.busy():
            raise AppError("Dictation is already running.", 409)
        async with self.lock:
            self.recording = True
            ended = False
            try:
                if not self.running():
                    yield dict(event="loading")
                await self.ensure()
                chosen = self.settings()
                # Technical terms pull everyday orders towards them. Orders are full of the names of apps instead.
                own = [line for line in chosen.vocabulary if line not in TERMS]
                await self.send(do="record", device=chosen.device, vocabulary=(own + self.names())[:200] if live else chosen.vocabulary, **({"limit": LIVE_LIMIT, "orders": True} if live else {}))
                while not ended:
                    event = await self.next(60)
                    ended = event["event"] in ("final", "error", "cancelled")
                    yield event
            except AppError as error:
                ended = True
                yield dict(event="error", text=str(error))
            finally:
                if not ended and self.running():
                    # The window closed or the chat changed. Stop listening at once.
                    with suppress(Exception):
                        await asyncio.shield(self.drain())
                self.recording = False
                self.touch()

    async def order(self, do: str):
        if self.recording and self.running():
            await self.send(do=do)

    async def transcribe(self, data: bytes) -> dict:
        async with self.lock:
            await self.ensure()
            try:
                import tempfile
                with tempfile.TemporaryDirectory(prefix="core-audio-") as folder:
                    path = Path(folder) / "audio.wav"
                    await asyncio.to_thread(path.write_bytes, data)
                    await self.send(do="transcribe", path=str(path), vocabulary=self.settings().vocabulary)
                    phrases = []
                    while True:
                        event = await self.next(300)
                        if event["event"] == "phrase":
                            phrases.append((event["at"], event["text"]))
                        elif event["event"] == "final":
                            return dict(text=event["text"], phrases=phrases, changes=event["changes"])
                        elif event["event"] == "error":
                            raise AppError(event["text"], 422)
            finally:
                self.touch()

    async def devices(self) -> list[str]:
        if os.name != "nt":
            return []
        from .speech_worker import devices
        return await asyncio.to_thread(devices)


def routes(app, speech: Speech, resources):
    app.state.speech = speech

    @app.get("/api/speech")
    async def status():
        return speech.status()

    @app.get("/api/speech/settings")
    async def settings():
        return dict(speech.settings().model_dump(), devices=await speech.devices())

    @app.put("/api/speech/settings")
    async def change(value: SpeechSettings):
        speech.save(value)
        return value

    @app.post("/api/speech/install")
    async def install():
        speech.start_install()
        return speech.status()

    @app.delete("/api/speech")
    async def remove():
        await speech.remove()
        return speech.status()

    @app.post("/api/speech/record")
    async def record(live: bool = False):
        if speech.busy():
            raise AppError("Dictation is already running.", 409)
        if not speech.installed():
            raise AppError("Speech recognition is not installed yet.", 409)

        async def lines():
            async for event in speech.record(live):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        return StreamingResponse(lines(), media_type="text/event-stream")

    @app.post("/api/speech/stop")
    async def stop():
        await speech.order("stop")
        return {}

    @app.post("/api/speech/cancel")
    async def cancel():
        await speech.order("cancel")
        return {}

    @app.get("/api/resources")
    async def report():
        return resources.report()
