"""A first model for someone who has none: one that fits this PC, fetched by Ollama when they press the button."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

from .contracts import AppError, Contract
from .network import offline

OLLAMA = "http://127.0.0.1:11434"
# Needed graphics memory, tag, name and size, as Ollama's library listed them in December 2026. All of them can use tools and read images.
CHOICES = ((23, "qwen3.8:27b", "Qwen 3.8 27B", 19), (11, "gemma4:12b", "Gemma 4 12B", 8), (9.5, "qwen3.5:9b", "Qwen 3.5 9B", 7.6),
           (5.9, "qwen3.5:4b", "Qwen 3.5 4B", 4), (0, "qwen3.5:2b", "Qwen 3.5 2B", 3.1))


def installed() -> int:
    """Bytes of memory in this PC."""
    if os.name != "nt":
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    import ctypes as c

    class Status(c.Structure):
        _fields_ = [("size", c.c_ulong), ("load", c.c_ulong), *((name, c.c_ulonglong) for name in ("total", "free", "pages", "free_pages", "virtual", "free_virtual", "extra"))]
    status = Status(size=c.sizeof(Status))
    c.windll.kernel32.GlobalMemoryStatusEx(c.byref(status))
    return status.total


def graphics() -> float:
    """Memory of the largest graphics card in GB. 0 when there is none of its own."""
    found = [0]
    try:
        if os.name == "nt":
            import winreg
            root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            for index in range(16):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{root}\{index:04}") as card:
                        size = winreg.QueryValueEx(card, "HardwareInformation.qwMemorySize")[0]
                        found.append(size if isinstance(size, int) else int.from_bytes(size, "little"))
                except OSError:
                    continue
        elif sys.platform == "darwin":
            # Apple chips share their memory. macOS lets a model use about two thirds of it.
            if os.uname().machine == "arm64":
                found.append(installed() * 2 // 3)
        else:
            found += [int(path.read_text()) for path in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total")]
            if tool := shutil.which("nvidia-smi"):
                said = subprocess.run([tool, "--query-gpu=memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
                found += [int(line) << 20 for line in said.split() if line.isdigit()]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return round(max(found) / 2**30, 1)


def fitting(card: float, memory: float) -> list[tuple]:
    """The largest that runs fully on the card first, then the next smaller one."""
    fits = [choice for choice in CHOICES if card >= choice[0]]
    if card < CHOICES[-2][0] and memory < 7:
        return []        # the smallest one would push everything else out
    return fits[:2]


class Offer(Contract):
    tag: str
    name: str
    size: float


class Starter(Contract):
    graphics: float
    memory: float
    offers: list[Offer]
    active: str = ""
    done: int = 0
    total: int = 0
    finished: str = ""
    detail: str = ""


class Order(Contract):
    tag: str


class Puller:
    def __init__(self):
        self.task, self.tag, self.parts, self.finished, self.detail = None, "", {}, "", ""

    @property
    def running(self) -> bool:
        return bool(self.task and not self.task.done())

    def start(self, client, tag: str):
        if self.running:
            return
        if tag not in [choice[1] for choice in CHOICES]:
            raise AppError("Core does not offer this model.", 422)
        if offline():
            raise AppError("Core is offline. Turn on web access in Settings under Privacy, then try again.", 409)
        self.tag, self.parts, self.finished, self.detail = tag, {}, "", ""
        self.task = asyncio.create_task(self.fetch(client, tag))

    async def fetch(self, client, tag: str):
        try:
            async with client.stream("POST", OLLAMA + "/api/pull", json={"model": tag}, timeout=httpx.Timeout(300, connect=4)) as response:
                if response.status_code != 200:
                    raise ValueError
                async for line in response.aiter_lines():
                    news = json.loads(line) if line.strip() else {}
                    if news.get("error"):
                        self.detail = "Ollama could not get the model: " + " ".join(str(news["error"]).split())[:200]
                        return
                    if news.get("digest") and type(news.get("total")) is int:
                        self.parts[news["digest"]] = (news.get("completed") or 0, news["total"])
                    if news.get("status") == "success":
                        self.finished = tag
            if not self.finished:
                raise ValueError
        except (httpx.HTTPError, ValueError, AttributeError, OSError):
            self.detail = "The download stopped. Check that Ollama is running, the connection and free disk space. It goes on where it stopped."

    async def close(self):
        if self.running:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


def routes(app):
    puller = app.state.puller = Puller()
    card = None

    async def status() -> Starter:
        nonlocal card
        if card is None:
            card = await asyncio.to_thread(graphics)
        memory = round(installed() / 2**30, 1)
        return Starter(graphics=card, memory=memory, offers=[Offer(tag=tag, name=name, size=size) for _, tag, name, size in fitting(card, memory)],
                       active=puller.tag if puller.running else "", done=sum(done for done, _ in puller.parts.values()), total=sum(total for _, total in puller.parts.values()),
                       finished=puller.finished, detail=puller.detail)

    @app.get("/api/starter")
    async def look() -> Starter:
        return await status()

    @app.post("/api/starter")
    async def pull(order: Order) -> Starter:
        puller.start(app.state.inference, order.tag)
        return await status()

    @app.delete("/api/starter")
    async def stop() -> Starter:
        await puller.close()
        return await status()
