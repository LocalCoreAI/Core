"""Runs a model file (GGUF) with llama.cpp, so that a model needs no other program that someone has to start and set up.

Core starts llama-server on an address only this PC can reach, with a key of its own, and closes it again. llama.cpp decides how much
of the model goes to the graphics card. Core only tells it to leave 1 GB free.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import zipfile

import httpx
from pydantic import BaseModel

from .contracts import AppError, ProviderConfig
from .network import offline

# This address in the settings means "the engine that Core runs". The real port is another one at every start.
OWN = ProviderConfig(kind="openai", base_url="http://127.0.0.1:7343/v1")
PROGRAM = "llama-server.exe" if os.name == "nt" else "llama-server"
CONTEXTS = tuple(k * 1024 for k in (8, 16, 32, 64, 128, 256))
CONTEXT = 32 * 1024
MARGIN_MIB = 1024        # graphics memory that stays free for Windows
CACHE_MIB = 2048         # RAM for chats that wait while another one or Pilot has its turn

# One tested release. The checksum is the one GitHub lists for it.
RELEASE = "b13843"
ARCHIVE = f"llama-{RELEASE}-bin-win-vulkan-x64.zip"
SOURCE = f"https://github.com/ggml-org/llama.cpp/releases/download/{RELEASE}/{ARCHIVE}"
SHA256 = "b2d798c1c77278afd09431fcb50a23cbfe76ca656863f9ddc0e8e76da0efec4d"
LARGEST = 80_000_000     # bytes of the archive, about 31 MB when this was written
UNPACKED = 600_000_000

SIZES = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


def facts(path: Path) -> dict:
    """What a model file says about itself: kind, name, longest context. Reads the first values only, never the model."""
    found = {}
    with path.open("rb") as file:
        def read(kind):
            raw = file.read(struct.calcsize("<" + kind))
            return struct.unpack("<" + kind, raw)[0]

        def words():
            length = read("Q")
            if length > 1_000_000:
                raise ValueError("length")
            return file.read(length).decode("utf8", "replace")
        try:
            if file.read(4) != b"GGUF" or read("I") not in (2, 3):
                raise ValueError("kind")
            read("Q")
            for _ in range(min(read("Q"), 2000)):
                name, kind = words(), read("I")
                if name.startswith("tokenizer."):
                    break           # the long lists begin here
                if kind == 8:
                    found[name] = words()
                elif kind == 9:
                    inner, count = read("I"), read("Q")
                    if inner == 8:
                        for _ in range(count):
                            words()
                    else:
                        file.seek(struct.calcsize("<" + SIZES[inner]) * count, 1)
                else:
                    found[name] = read(SIZES[kind])
        except (struct.error, KeyError, ValueError, OverflowError) as error:
            raise ValueError("This is not a complete GGUF model file.") from error
    return found


def longest(about: dict) -> int | None:
    value = about.get(f"{about.get('general.architecture')}.context_length")
    return value if type(value) is int and value > 0 else None


def parts(path: Path) -> list[Path]:
    """Large models come in several files next to each other."""
    split = re.fullmatch(r"(.*-)(\d{5})-of-(\d{5})(\.gguf)", path.name, re.I)
    if not split:
        return [path]
    return [path.with_name(f"{split[1]}{i:05}-of-{split[3]}{split[4]}") for i in range(1, int(split[3]) + 1)]


def eyes(model: Path) -> Path | None:
    """The file that lets this model see pictures, when it lies next to it or in a folder called vision."""
    fits = []
    for folder in (model.parent, model.parent / "vision"):
        with_eyes = []
        for path in sorted(folder.glob("*.gguf"))[:60] if folder.is_dir() else ():
            if re.search(r"mmproj|vision", path.name, re.I):
                try:
                    about = facts(path)
                except (OSError, ValueError):
                    continue
                if about.get("general.architecture") == "clip" and about.get("clip.has_vision_encoder"):
                    with_eyes.append(path)
        fits += with_eyes
    # Two of them in one folder can belong to two models. Guessing wrong would keep the model from starting.
    return fits[0] if len(fits) == 1 else None


class Choice(BaseModel):
    model: str = ""
    program: str = ""
    context: int = CONTEXT


class Pick(BaseModel):
    model: str | None = None
    program: str | None = None


class FileStatus(BaseModel):
    active: bool = False         # Core uses the model file now
    model: str = ""
    size: int = 0
    images: bool = False
    program: str = ""
    downloading: bool = False
    done: int = 0
    detail: str = ""


def load(folder: Path) -> Choice:
    try:
        return Choice.model_validate_json((folder / "model-file.json").read_bytes())
    except (OSError, ValueError):
        return Choice()


def save(folder: Path, choice: Choice):
    dest = folder / "model-file.json"
    staged = dest.with_suffix(".tmp")
    staged.write_text(choice.model_dump_json(indent=1), encoding="utf8")
    staged.replace(dest)


def program(folder: Path, choice: Choice) -> Path | None:
    """The llama.cpp to use: the chosen one, the one Core got, or one that is installed on this PC."""
    if choice.program and (own := Path(choice.program)).is_file():
        return own
    got = folder / "llama.cpp" / RELEASE / PROGRAM
    if got.is_file():
        return got
    installed = shutil.which("llama-server")
    return Path(installed) if installed else None


def checked_model(path: str) -> Path:
    model = Path(path)
    if not model.is_absolute() or model.suffix.lower() != ".gguf" or not model.is_file():
        raise AppError("Choose a model file that ends in .gguf.", 422)
    model = parts(model)[0]
    if missing := [part.name for part in parts(model) if not part.is_file()]:
        raise AppError(f"This model has several files, and {missing[0]} is missing next to it.", 422)
    try:
        about = facts(model)
    except (OSError, ValueError):
        raise AppError("Core cannot read this model file. The download may be incomplete.", 422) from None
    if about.get("general.architecture") == "clip":
        raise AppError("This file is only the part that sees pictures. Choose the model itself. Core finds this part next to it.", 422)
    return model


def checked_program(path: str) -> Path:
    chosen = Path(path)
    if not chosen.is_absolute() or chosen.name.lower() != PROGRAM or not chosen.is_file():
        raise AppError(f"Choose the file {PROGRAM} from the llama.cpp folder.", 422)
    return chosen


def leash(process) -> object | None:
    """Windows closes the engine together with Core, also when Core ends by a crash."""
    if os.name != "nt":
        return None
    import ctypes as c
    api = c.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = c.c_void_p
    job = c.c_void_p(api.CreateJobObjectW(None, None))
    limits = c.create_string_buffer(144)
    c.c_uint32.from_buffer(limits, 16).value = 0x2000
    handle = process._transport.get_extra_info("subprocess")._handle
    if not job or not api.SetInformationJobObject(job, 9, limits, 144) or not api.AssignProcessToJobObject(job, c.c_void_p(int(handle))):
        if job:
            api.CloseHandle(job)
        return None
    return job


def reason(log: bytes, code: int | None) -> str:
    """Why llama.cpp ended, in words that say what to do."""
    text = log.decode("utf8", "replace").lower()
    if code in (0xC0000135, -1073741515):
        return "llama.cpp needs the Microsoft Visual C++ package. Install it from Microsoft, then try again."
    if "unknown model architecture" in text or "unknown pre-tokenizer" in text or "unknown projector type" in text:
        return "This llama.cpp is too old for this model. Get a newer one, then try again."
    if "invalid argument" in text or "unknown argument" in text:
        return "This llama.cpp is too old for Core. Get a newer one, then try again."
    if re.search(r"out of (device |host )?memory|outofdevicememory|outofhostmemory|failed to allocate|unable to allocate|bad allocation", text):
        return "There is not enough memory for this model. Close games and other models, or choose a smaller file."
    if "tensor" in text and ("not within the file bounds" in text or "corrupted" in text):
        return "The model file is incomplete. Download it again."
    return "llama.cpp could not start this model. engine.log in Core's data folder has the details."


class FileEngine:
    own = True

    def __init__(self, folder: Path, choice: Choice):
        self.folder, self.choice = Path(folder), choice
        self.process = self.job = None
        self.blind, self.note = False, ""       # blind: the part that sees did not fit this llama.cpp
        self.key = secrets.token_hex(32)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/v1"

    def command(self, exe: Path, model: Path) -> list[str]:
        args = [str(exe), "--model", str(model), "--alias", re.sub(r"-00001-of-\d{5}$", "", model.stem), "--host", "127.0.0.1", "--port", str(self.port),
                "--ctx-size", str(self.choice.context), "--parallel", "1", "--fit-target", str(MARGIN_MIB), "--cache-ram", str(CACHE_MIB),
                "--jinja", "--no-webui", "--offline"]
        if not self.blind and (seeing := eyes(model)):
            args += ["--mmproj", str(seeing)]
        return args

    def environment(self, exe: Path) -> dict[str, str]:
        """Nothing of the user's own settings for llama.cpp, and the key not on the command line, where other programs could read it."""
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "HOME"}}
        # The folder of Core's Python has the C runtime, which a fresh Windows does not have.
        folders = [str(exe.parent), str(Path(sys.executable).parent)]
        if "SYSTEMROOT" in env:
            folders.append(str(Path(env["SYSTEMROOT"]) / "System32"))
        return env | {"PATH": os.pathsep.join(folders), "LLAMA_API_KEY": self.key}

    async def launch(self) -> dict:
        if self.process is not None:
            raise RuntimeError("The engine runs already.")
        model = await asyncio.to_thread(checked_model, self.choice.model)
        exe = await asyncio.to_thread(program, self.folder, self.choice)
        if exe is None:
            raise AppError("llama.cpp is missing. Get it in Settings under Models.", 422)
        command = await asyncio.to_thread(self.command, exe, model)
        log = self.folder / "engine.log"
        with log.open("wb") as out:
            self.process = await asyncio.create_subprocess_exec(
                *command, cwd=exe.parent, env=self.environment(exe), stdin=asyncio.subprocess.DEVNULL, stdout=out, stderr=out,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.job = leash(self.process)
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=5, headers={"Authorization": "Bearer " + self.key}) as client, asyncio.timeout(900):
                while self.process.returncode is None:
                    await asyncio.sleep(.4)
                    try:
                        if not (await client.get(self.url[:-3] + "/health")).is_success:
                            continue
                        props = (await client.get(self.url[:-3] + "/props")).json()
                    except (httpx.RequestError, ValueError):
                        continue
                    size = (props.get("default_generation_settings") or {}).get("n_ctx")
                    return {"max_context": size if type(size) is int and size > 0 else self.choice.context}
            said, code = log.read_bytes()[-200_000:], self.process.returncode
        except BaseException:
            await self.stop()
            raise
        await self.stop()
        if "--mmproj" in command and re.search(rb"mmproj|projector|mtmd|clip", said.split(b"--mmproj", 1)[-1] if b"--mmproj" in said else said, re.I):
            # A model that only reads is better than none.
            self.blind, self.note = True, "The file for images does not fit this version of llama.cpp, so the model runs without images."
            return await self.launch()
        raise AppError(reason(said, code), 502)

    async def stop(self):
        process, self.process = self.process, None
        if process and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 15)
            except TimeoutError:
                process.kill()
                await process.wait()
        if self.job:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(self.job)
            self.job = None


def unpack(archive: Path, folder: Path):
    """All files next to each other, whatever folders the archive has."""
    staged = folder.with_name(folder.name + ".part")
    shutil.rmtree(staged, ignore_errors=True)
    staged.mkdir(parents=True)
    try:
        with zipfile.ZipFile(archive) as box:
            files = [item for item in box.infolist() if not item.is_dir()]
            names = [Path(item.filename.replace("\\", "/")).name for item in files]
            if sum(item.file_size for item in files) > UNPACKED or len({name.lower() for name in names}) != len(names) or PROGRAM not in names:
                raise ValueError("archive")
            for item, name in zip(files, names):
                with box.open(item) as source, (staged / name).open("wb") as target:
                    shutil.copyfileobj(source, target)
        shutil.rmtree(folder, ignore_errors=True)
        staged.replace(folder)
    finally:
        shutil.rmtree(staged, ignore_errors=True)


class Getter:
    """Gets llama.cpp from its own page on GitHub, when someone asks for it."""
    def __init__(self, folder: Path, transport=None):
        self.folder, self.transport = Path(folder) / "llama.cpp", transport
        self.task, self.done, self.detail = None, 0, ""

    @property
    def running(self) -> bool:
        return bool(self.task and not self.task.done())

    def start(self):
        if self.running:
            return
        if os.name != "nt":
            raise AppError("Core can get llama.cpp only on Windows. Install it yourself, and Core finds it.", 422)
        if offline():
            raise AppError("Core is offline. Allow connections in Settings, then try again.", 409)
        self.done, self.detail = 0, ""
        self.task = asyncio.create_task(self.fetch())

    async def fetch(self):
        part = self.folder / (ARCHIVE + ".part")
        try:
            await asyncio.to_thread(self.folder.mkdir, parents=True, exist_ok=True)
            digest = hashlib.sha256()
            async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30), transport=self.transport,
                                         headers={"User-Agent": "Core/0.1 (Windows desktop app)"}) as client:
                async with client.stream("GET", SOURCE) as response:
                    response.raise_for_status()
                    with part.open("wb") as target:
                        async for block in response.aiter_bytes(1 << 20):
                            self.done += len(block)
                            if self.done > LARGEST:
                                raise ValueError("size")
                            digest.update(block)
                            await asyncio.to_thread(target.write, block)
            if digest.hexdigest() != SHA256:
                raise ValueError("checksum")
            await asyncio.to_thread(unpack, part, self.folder / RELEASE)
        except (httpx.HTTPError, OSError, ValueError, zipfile.BadZipFile) as error:
            self.detail = ("The download did not match its checksum, so it was removed. Try again." if isinstance(error, (ValueError, zipfile.BadZipFile))
                           else "The download stopped. Check the connection and free disk space, then try again.")
        finally:
            part.unlink(missing_ok=True)

    async def close(self):
        if self.running:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


def routes(app, manager, store, editable, loaded):
    getter = Getter(manager.folder) if manager else None
    app.state.getter = getter

    def status() -> FileStatus:
        if not manager:
            return FileStatus()
        choice = load(manager.folder)
        model = Path(choice.model) if choice.model else None
        there = bool(model and model.is_file())
        found = program(manager.folder, choice)
        return FileStatus(active=store.provider() == OWN, model=choice.model, images=bool(there and eyes(model)), program=str(found or ""),
                          size=sum(part.stat().st_size for part in parts(model) if part.is_file()) if there else 0,
                          downloading=getter.running, done=getter.done, detail=getter.detail)

    @app.get("/api/engine/file")
    async def file_status() -> FileStatus:
        return await asyncio.to_thread(status)

    @app.put("/api/engine/file")
    async def use_file(pick: Pick) -> FileStatus:
        """Remembers the choice. With a model and llama.cpp both there, Core changes over to it at once."""
        editable()
        if not manager:
            raise AppError("This Core does not run models itself.", 409)
        choice = load(manager.folder)
        if pick.program is not None:
            choice.program = str(checked_program(pick.program)) if pick.program else ""
        if pick.model is not None:
            model = await asyncio.to_thread(checked_model, pick.model)
            limit = longest(await asyncio.to_thread(facts, model))
            if choice.model != str(model):
                choice.model, choice.context = str(model), min(CONTEXT, limit or CONTEXT)
        await asyncio.to_thread(save, manager.folder, choice)
        if choice.model and await asyncio.to_thread(program, manager.folder, choice):
            checked_model(choice.model)
            await manager.close()
            store.configure_provider(OWN)
            await manager.start(store)
            loaded()
        return await asyncio.to_thread(status)

    @app.post("/api/engine/program")
    async def get_program() -> FileStatus:
        if not manager:
            raise AppError("This Core does not run models itself.", 409)
        getter.start()
        return await asyncio.to_thread(status)
