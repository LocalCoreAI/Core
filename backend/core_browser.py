"""Lets Core look at a page it builds: a picture, the words on it, errors, and clicks and typing to try it out.

It starts a Chromium browser that is already on this PC, without a window or sound and with an empty profile that is deleted afterwards. So it
never sees the user's tabs, passwords or sign-ins. It only opens this PC's own servers and files inside the chat's folder, and the page
itself can only load from this PC as well: everything else is refused, so looking at a page sends nothing out."""
import asyncio
import base64
import functools
import json
import os
import re
import secrets
import shutil
import struct
import tempfile
from contextlib import suppress
from pathlib import Path
from time import monotonic
from urllib.parse import unquote, urlsplit

from . import system
from .core_programs import Cage

START_SECONDS = 15
LOAD_SECONDS = 12
WORDS = 5_000
LOCAL = ("localhost", "127.0.0.1", "::1")


class BrowserTrouble(Exception):
    pass


@functools.cache
def found() -> Path | None:
    """A browser that understands the DevTools protocol."""
    if system.WINDOWS:
        import winreg
        for name in ("msedge.exe", "chrome.exe", "brave.exe", "vivaldi.exe"):
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                with suppress(OSError):
                    path = Path(winreg.QueryValue(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}").strip('"'))
                    if path.is_file():
                        return path
        return None
    places = [Path(f"/Applications/{name}.app/Contents/MacOS/{name}") for name in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium")]
    named = [shutil.which(name) for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser")]
    return next((path for path in (*places, *(Path(name) for name in named if name)) if path.is_file()), None)


class Wire:
    """The small part of WebSocket that a browser on the same PC needs."""
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def open(cls, port: int, path: str):
        reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=1 << 20)
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        answer = await reader.readuntil(b"\r\n\r\n")
        if b" 101 " not in answer.split(b"\r\n", 1)[0]:
            raise BrowserTrouble("The browser refused the connection.")
        return cls(reader, writer)

    async def send(self, text: str, kind=1):
        body, mask = text.encode() if isinstance(text, str) else text, secrets.token_bytes(4)
        size = len(body)
        head = bytes([0x80 | kind]) + (bytes([0x80 | size]) if size < 126 else b"\xfe" + struct.pack(">H", size) if size < 65536 else b"\xff" + struct.pack(">Q", size))
        cover = (mask * (size // 4 + 1))[:size]
        self.writer.write(head + mask + (int.from_bytes(body, "big") ^ int.from_bytes(cover, "big")).to_bytes(size, "big"))
        await self.writer.drain()

    async def receive(self) -> str:
        whole = b""
        while True:
            first, second = await self.reader.readexactly(2)
            size = second & 127
            if size > 125:
                size = struct.unpack(">H" if size == 126 else ">Q", await self.reader.readexactly(2 if size == 126 else 8))[0]
            if len(whole) + size > 60_000_000:
                raise BrowserTrouble("The page is too large to look at.")
            body = await self.reader.readexactly(size)
            kind = first & 15
            if kind == 8:
                raise BrowserTrouble("The browser closed the page.")
            if kind == 9:
                await self.send(body, 10)
            elif kind < 3:
                whole += body
                if first & 0x80:
                    return whole.decode("utf-8", "replace")


class Browser:
    """One browser for one look."""
    def __init__(self, program: Path, allowed):
        self.program, self.allowed = program, allowed
        self.folder = self.process = self.cage = self.wire = self.task = None
        self.next, self.waiting, self.session = 0, {}, None
        self.notes: list[str] = []
        self.refused: set[str] = set()
        self.loaded = asyncio.Event()
        self.open = 0           # requests that are not finished
        self.quiet = monotonic()

    async def __aenter__(self):
        self.folder = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="core-browser-"))
        try:
            await self.start()
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def start(self):
        kept = {key: value for key, value in os.environ.items() if not key.upper().startswith(("CORE_", "WORKBENCH_"))}
        self.process = await asyncio.create_subprocess_exec(
            str(self.program), "--headless=new", "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1", f"--user-data-dir={self.folder}",
            "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-component-update",
            "--disable-default-apps", "--disable-domain-reliability", "--metrics-recording-only", "--no-pings", "--mute-audio", "--hide-scrollbars", "--password-store=basic",
            # Plain addresses, also those of WebSockets and workers, end at a proxy that does not exist.
            "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=localhost;127.0.0.1;[::1]",
            # Names other than this PC do not even reach the name server.
            "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE localhost , EXCLUDE 127.0.0.1", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "about:blank", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, env=kept,
            creationflags=system.QUIET, start_new_session=not system.WINDOWS)
        self.cage = Cage(self.process)
        place, end = self.folder / "DevToolsActivePort", monotonic() + START_SECONDS
        while True:
            with suppress(OSError, ValueError):
                port, path = place.read_text().split("\n")[:2]
                self.wire = await Wire.open(int(port), path.strip())
                break
            if self.process.returncode is not None or monotonic() > end:
                raise BrowserTrouble("The browser did not start.")
            await asyncio.sleep(.05)
        self.task = asyncio.create_task(self.listen())
        target = (await self.ask("Target.createTarget", url="about:blank"))["targetId"]
        self.session = (await self.ask("Target.attachToTarget", targetId=target, flatten=True))["sessionId"]
        await asyncio.gather(*(self.ask(name) for name in ("Page.enable", "Runtime.enable", "Log.enable", "Network.enable")),
                             self.ask("Fetch.enable", patterns=[{"urlPattern": "*"}]), self.ask("Browser.setDownloadBehavior", behavior="deny"))

    async def __aexit__(self, *_):
        if self.task:
            self.task.cancel()
        if self.cage:
            self.cage.end()
        if self.process and self.process.returncode is None:
            with suppress(ProcessLookupError, OSError):
                self.process.kill()
        if self.process:
            with suppress(TimeoutError):
                await asyncio.wait_for(self.process.wait(), 5)
        if self.wire:
            self.wire.writer.close()
        for _ in range(20):
            # The files are free a moment after the last process is gone.
            await asyncio.to_thread(shutil.rmtree, self.folder, True)
            if not self.folder.exists():
                break
            await asyncio.sleep(.1)

    async def ask(self, method: str, **params):
        self.next += 1
        answer = self.waiting[self.next] = asyncio.get_running_loop().create_future()
        await self.wire.send(json.dumps({"id": self.next, "method": method, "params": params} | ({"sessionId": self.session} if self.session else {})))
        async with asyncio.timeout(LOAD_SECONDS):
            return await answer

    def note(self, text: str):
        text = " ".join(str(text).split())[:400]
        if text and not text.endswith("/favicon.ico") and text not in self.notes and len(self.notes) < 30:
            self.notes.append(text)

    async def listen(self):
        try:
            while True:
                message = json.loads(await self.wire.receive())
                if "id" in message:
                    answer = self.waiting.pop(message["id"], None)
                    if answer and not answer.done():
                        if "error" in message:
                            answer.set_exception(BrowserTrouble(message["error"].get("message", "The browser refused this.")))
                        else:
                            answer.set_result(message.get("result", {}))
                else:
                    await self.hear(message.get("method"), message.get("params") or {})
        except (OSError, EOFError, ValueError, BrowserTrouble) as error:
            for answer in self.waiting.values():
                if not answer.done():
                    answer.set_exception(BrowserTrouble(str(error) or "The browser ended."))

    async def tell(self, method: str, **params):
        """Asks without waiting, because the one who listens cannot wait for an answer."""
        self.next += 1
        await self.wire.send(json.dumps({"id": self.next, "method": method, "params": params, "sessionId": self.session}))

    async def hear(self, method, params):
        if method == "Fetch.requestPaused":
            address = params["request"]["url"]
            if self.allowed(address):
                await self.tell("Fetch.continueRequest", requestId=params["requestId"])
            else:
                host = urlsplit(address).hostname or address
                if host not in self.refused:
                    self.refused.add(host)
                    self.note(f"Not loaded, because this view only reaches this PC: {address[:160]}")
                await self.tell("Fetch.failRequest", requestId=params["requestId"], errorReason="BlockedByClient")
        elif method == "Page.loadEventFired":
            self.loaded.set()
        elif method == "Page.javascriptDialogOpening":
            self.note(f"The page opened a dialog ({params.get('type')}): {params.get('message')}")
            await self.tell("Page.handleJavaScriptDialog", accept=True)
        elif method == "Runtime.exceptionThrown":
            detail = params.get("exceptionDetails", {})
            words = (detail.get("exception") or {}).get("description") or detail.get("text")
            self.note(f"Error: {words} ({(detail.get('url') or 'page').rsplit('/', 1)[-1]}:{detail.get('lineNumber', 0) + 1})")
        elif method == "Runtime.consoleAPICalled" and params.get("type") in ("error", "warning", "assert"):
            self.note(f"Console {params['type']}: " + " ".join(str(part.get("value", part.get("description", ""))) for part in params.get("args", [])))
        elif method == "Log.entryAdded" and params["entry"].get("level") == "error" and "ERR_BLOCKED_BY_CLIENT" not in params["entry"].get("text", ""):
            self.note(f"{params['entry'].get('text')} {params['entry'].get('url', '')}")
        elif method == "Network.requestWillBeSent":
            self.open += 0 if params.get("redirectResponse") else 1
            self.quiet = monotonic()
        elif method in ("Network.loadingFinished", "Network.loadingFailed"):
            self.open, self.quiet = max(0, self.open - 1), monotonic()

    async def settle(self, longest=3.0):
        """Waits until the page stops loading, but not for one that always does."""
        end = monotonic() + longest
        await asyncio.sleep(.15)
        while monotonic() < end and (self.open or monotonic() - self.quiet < .3):
            await asyncio.sleep(.05)

    async def go(self, address: str, width: int, height: int):
        await self.ask("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 600)
        self.loaded.clear()
        answer = await self.ask("Page.navigate", url=address)
        if problem := answer.get("errorText"):
            raise BrowserTrouble(f"The page did not open: {problem}. Is the server running?" if address.startswith("http") else f"The page did not open: {problem}.")
        with suppress(TimeoutError):
            await asyncio.wait_for(self.loaded.wait(), LOAD_SECONDS)
        await self.settle()

    async def run(self, script: str):
        answer = await self.ask("Runtime.evaluate", expression=script, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in answer:
            raise BrowserTrouble("The page could not be read.")
        return answer.get("result", {}).get("value")

    async def place(self, name: str) -> dict:
        """The middle of a control, found by its selector, label or words."""
        spot = await self.run(FIND % json.dumps(name))
        if not spot:
            raise BrowserTrouble(f"There is nothing visible on the page that matches “{name}”.")
        return spot

    async def click(self, name: str):
        spot = await self.place(name)
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            await self.ask("Input.dispatchMouseEvent", type=kind, x=spot["x"], y=spot["y"], button="none" if kind == "mouseMoved" else "left", clickCount=0 if kind == "mouseMoved" else 1)
        await self.settle(2)

    async def type(self, name: str, text: str):
        await self.click(name)
        await self.run("(() => { const e = document.activeElement; if (e && e.select) e.select(); })()")
        await self.ask("Input.insertText", text=text)
        await self.settle(1)

    async def press(self, key: str):
        code = KEYS.get(key.lower())
        name, number = code or (key, ord(key.upper()) if len(key) == 1 else 0)
        text = "\r" if name == "Enter" else key if len(key) == 1 else ""
        await self.ask("Input.dispatchKeyEvent", type="keyDown", key=name, windowsVirtualKeyCode=number, **({"text": text} if text else {}))
        await self.ask("Input.dispatchKeyEvent", type="keyUp", key=name, windowsVirtualKeyCode=number)
        await self.settle(2)

    async def picture(self) -> bytes:
        return base64.b64decode((await self.ask("Page.captureScreenshot", format="png"))["data"])


KEYS = {"enter": ("Enter", 13), "tab": ("Tab", 9), "escape": ("Escape", 27), "backspace": ("Backspace", 8), "delete": ("Delete", 46), "space": (" ", 32),
        "arrowup": ("ArrowUp", 38), "arrowdown": ("ArrowDown", 40), "arrowleft": ("ArrowLeft", 37), "arrowright": ("ArrowRight", 39)}

FIND = r"""(() => {
  const name = %s, seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const flat = t => (t || '').replace(/\s+/g, ' ').trim().toLowerCase(), want = flat(name);
  let found = null;
  try { found = [...document.querySelectorAll(name)].find(seen); } catch {}
  if (!found) {
    const all = [...document.querySelectorAll('button,a,input,select,textarea,label,summary,[role],[onclick],[contenteditable]')].filter(seen);
    const words = e => [e.innerText, e.value, e.placeholder, e.title, e.getAttribute('aria-label'), e.labels && e.labels[0] && e.labels[0].innerText, e.name].map(flat);
    found = all.find(e => words(e).includes(want)) || all.find(e => words(e).some(t => t && t.includes(want))) ||
      [...document.querySelectorAll('body *')].filter(e => seen(e) && flat(e.innerText) === want).pop();
  }
  if (!found) return null;
  found.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  const r = found.getBoundingClientRect();
  return {x: r.x + r.width / 2, y: r.y + r.height / 2};
})()"""


def file_of(address: str) -> Path:
    """The real file behind a file address, after links."""
    path = unquote(urlsplit(address).path)
    return Path(os.path.realpath(path[1:] if re.match(r"/[A-Za-z]:", path) else path))


def on_this_pc(address: str, folder: Path) -> bool:
    """What a page may load: this PC's own servers and files below the folder."""
    parts = urlsplit(address)
    if parts.scheme in ("data", "blob", "about"):
        return True
    if parts.scheme in ("http", "https", "ws", "wss"):
        return parts.hostname in LOCAL
    if parts.scheme == "file" and not parts.netloc:
        with suppress(OSError, ValueError):
            return file_of(address).is_relative_to(folder)
    return False
