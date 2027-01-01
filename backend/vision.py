"""Optional image reading for the local model.

There are two readers. The one for Radeon RX 9000 cards reads a picture in 0.1 to 0.2 seconds and takes 1.5 GB of graphics
memory. The one for the processor takes 1 to 3 seconds. The engine uses it by itself when the first one cannot start or finds
no room.

On a card with 16 GB the reader is there from the start. The model is as fast beside it (99 and 105 tokens per second), and making room for it in
the middle of a task took 17 seconds and left the model slower than before. On a smaller card it starts with the first picture and stops when idle.
"""
import asyncio
import hashlib
import os
from pathlib import Path

import httpx
from pydantic import BaseModel

from .contracts import AppError
from .images import READER_TOKENS
from .network import offline
from .starter import graphics

READER = Path(__file__).resolve().parents[1]/"vision/strata-vision.exe"
GPU_READER = READER.with_name("strata-vision-hip.exe")
NAME = "mmproj-Qwen4-35B-A3B-BF16.gguf"
SIZE = 902_822_048
SHA256 = "93d26db1c905ea7fe0635cd85ff7622c477b94dc5d6fbe3f9926a14ad123d69a"
SOURCE = ("https://huggingface.co/ukisai/Swift-Qwen4-35B-A3B-GSQ-RCO-GGUF/resolve/"
          "e7d39139c8de44ba535ae9b10c56bfa34870f160/" + NAME)


ROOM_MIB = 1536   # what it takes on the card (1,480 MiB). The usual 2,048 pushed out more experts and took longer
STAYS_GB = 14     # a card this large has room for the reader and the model at the same time
IDLE = 180        # seconds without a picture until the reader gives its memory back
fast = False      # the engine that runs now reads pictures on the graphics card


class VisionStatus(BaseModel):
    state: str
    done: int = 0
    total: int = SIZE
    detail: str = ""


def projector(profile) -> Path | None:
    args = profile.get("args") or []
    if "--model" not in args[:-1] or profile.get("arch") != "qwen4exp":
        return None
    return Path(args[args.index("--model")+1]).parent.parent/"qwen4-vision"/NAME


def section(profile) -> dict | None:
    """The engine's image settings, or None when a part is missing."""
    if profile.get("vision"):
        return None
    path = projector(profile)
    if not path or not READER.is_file() or not path.is_file() or path.stat().st_size != SIZE:
        return None
    args = profile["args"]
    found = {"exe":str(READER),"mmproj":str(path),"model":args[args.index("--model")+1],"gpu":False,
             "threads":max(2,min(12,(os.cpu_count() or 8)//2)),"max_tokens":READER_TOKENS}
    if profile.get("backend") == "hip" and GPU_READER.is_file() and libraries(profile):
        found.update(exe=str(GPU_READER),cpu_exe=str(READER),gpu=True)
        if graphics() < STAYS_GB:
            found.update(elastic=True,elastic_idle_s=IDLE,elastic_mib=ROOM_MIB)
    return found


def libraries(profile) -> Path | None:
    """The folder with the engine's own AMD libraries. The reader for the graphics card uses the same ones."""
    folder = Path(profile.get("exe") or "").parent/"rocm/bin"
    return folder if (folder/"hipblas.dll").is_file() else None


class Installer:
    def __init__(self, manager):
        self.manager = manager
        self.task = None
        self.done = 0
        self.detail = ""

    def profile(self):
        import json
        try:
            return json.loads(self.manager.engine.profile.read_bytes())
        except (AttributeError, OSError, ValueError):
            return {}

    def status(self) -> VisionStatus:
        if self.task and not self.task.done():
            return VisionStatus(state="downloading",done=self.done)
        profile = self.profile()
        if section(profile) or profile.get("vision"):
            return VisionStatus(state="ready",done=SIZE)
        state = "missing" if READER.is_file() and projector(profile) else "unsupported"
        return VisionStatus(state=state,detail=self.detail)

    def start(self):
        if self.status().state != "missing":
            return
        if offline():
            raise AppError("Core is offline. Allow connections in Settings, then try again.",409)
        self.done, self.detail = 0, ""
        self.task = asyncio.create_task(self.fetch(projector(self.profile())))

    async def fetch(self, path: Path):
        part = path.with_suffix(".part")
        try:
            await asyncio.to_thread(path.parent.mkdir,parents=True,exist_ok=True)
            digest = hashlib.sha256()
            async with httpx.AsyncClient(follow_redirects=True,timeout=httpx.Timeout(30),
                                         headers={"User-Agent":"Core/0.1 (Windows desktop app)"}) as client:
                async with client.stream("GET",SOURCE) as response:
                    response.raise_for_status()
                    with part.open("wb") as target:
                        async for block in response.aiter_bytes(1<<20):
                            self.done += len(block)
                            if self.done > SIZE:
                                raise ValueError("size")
                            digest.update(block)
                            await asyncio.to_thread(target.write,block)
            if self.done != SIZE or digest.hexdigest() != SHA256:
                raise ValueError("checksum")
            part.replace(path)
        except (httpx.HTTPError, OSError, ValueError) as error:
            self.detail = ("The download did not match its checksum, so it was removed. Try again." if isinstance(error,ValueError)
                           else "The download stopped. Check the connection and free disk space, then try again.")
        finally:
            part.unlink(missing_ok=True)


def routes(app, manager, editable):
    installer = Installer(manager)
    app.state.vision = installer

    @app.get("/api/vision")
    async def status() -> VisionStatus:
        return installer.status() if manager else VisionStatus(state="unsupported")

    @app.post("/api/vision/install")
    async def install() -> VisionStatus:
        if manager:
            installer.start()
        return await status()

    @app.post("/api/vision/load")
    async def load() -> VisionStatus:
        """Restart the engine once, so it picks up the new part."""
        editable()
        if manager and manager.state=="ready" and installer.status().state=="ready":
            await manager.change(manager.allocation,reload=True)
        return await status()
