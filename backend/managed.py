"""Supervise only the server Core created, using PolyStrata's owner pipe."""
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from contextlib import asynccontextmanager, suppress
from time import monotonic
import httpx

from . import graphics, own_engine, system, vision
from .contracts import AppError
from .engine_profiles import tuned


LOOK = 5.            # seconds between two looks at the graphics card
LASTING = 4          # looks in a row that must find the VRAM free
WORTH = 1536         # MiB more that are worth a new start of about ten seconds
TIGHT = 384          # MiB free on the whole card. With less, Windows moves parts of the engine to system memory
SPILLED = 1200       # MiB of the engine that lie in system memory. A few hundred always do. More halves its speed
REST = 300.          # seconds before the next one
# The releases that were tested with Core, the newest first: the server and the engine for Radeon RX 9000 cards on Windows. Core only starts these files.
RELEASES = (
    ("13fc55b6fe23fc2f9092ba8ebf3a7ac7b3a0f8425c1190ac826c4a3bf64e9162","6d00020a76d3721acf5f9443ef3f15a6693637e2eb1ced5f71849f58d703b80d"),   # 0.2.20-poly.19
    ("2663953ddb6a8ea186cd79e4fb3c64d9fa4cb09dfe2d79f9cefc00e0c82851d1","7f338ab8fceff2ae838de04e86e24ea81f2c29c936b7b25c83cacd4edf5ca3c2"),   # 0.2.20-poly.18
)


def digest(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source,"sha256").hexdigest()


def running() -> list[int]:
    """The PolyStrata engines on this PC, by process id."""
    if os.name != "nt":
        return []
    import ctypes as c
    from ctypes import wintypes as w

    class Entry(c.Structure):
        _fields_ = [("size",w.DWORD),("usage",w.DWORD),("pid",w.DWORD),("heap",c.c_size_t),("module",w.DWORD),("threads",w.DWORD),
                    ("parent",w.DWORD),("priority",w.LONG),("flags",w.DWORD),("name",w.WCHAR*260)]
    kernel = c.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = c.c_void_p
    shot = kernel.CreateToolhelp32Snapshot(2,0)
    if shot in (None,c.c_void_p(-1).value):
        return []
    entry, found = Entry(size=c.sizeof(Entry)), []
    try:
        more = kernel.Process32FirstW(c.c_void_p(shot),c.byref(entry))
        while more:
            if entry.name.lower()=="strata-poly.exe":
                found.append(entry.pid)
            more = kernel.Process32NextW(c.c_void_p(shot),c.byref(entry))
    finally:
        kernel.CloseHandle(c.c_void_p(shot))
    return found


def engines() -> int:
    """A second engine would find no VRAM and crawl in system RAM until it is closed."""
    return len(running())


async def settled(limit=6.):
    """Windows takes a moment to give back the VRAM of a program that ended. An engine that starts before that claims too little for as long as it runs."""
    last, waited = await asyncio.to_thread(graphics.taken), 0.
    while last and waited < limit:
        await asyncio.sleep(.5)
        waited += .5
        now = await asyncio.to_thread(graphics.taken)
        if now >= last-64:
            return
        last = now


class Engine:
    own = False      # PolyStrata, not a model file of the user

    def __init__(self, terminal, profile, folder, python=sys.executable):
        self.terminal = Path(terminal).resolve()
        self.profile = self.terminal / profile
        self.python = python
        self.folder = Path(folder)
        self.process = None
        self.key = secrets.token_hex(32)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/v1"
        self.spare = None    # MiB of VRAM that it leaves free on purpose. None when it cannot be told.

    def leaves(self, profile):
        """The engine claims its VRAM once, when it starts. Only then does a new start bring more."""
        args = profile.get("args") or []
        if profile.get("backend") != "hip" or "--vram-pool" not in args:
            return None
        try:
            return int(args[args.index("--vram-reserve-mib")+1]) + int((profile.get("env") or {}).get("STRATA_WDDM_MARGIN_MIB",1024))
        except (ValueError, IndexError):
            return None

    async def launch(self):
        if self.process is not None:
            raise RuntimeError("The managed engine already has an owner.")
        entry = self.terminal/"serve/server.py"
        binary = self.terminal/"engine-poly/strata-poly.exe"
        if (await asyncio.to_thread(digest,entry),await asyncio.to_thread(digest,binary)) not in RELEASES:
            raise RuntimeError("Core does not know this version of PolyStrata yet. Update Core, or install PolyStrata 0.2.20-poly.19.")
        raw = self.profile.read_bytes()
        profile = json.loads(raw)
        if Path(profile["exe"]).resolve()!=binary or profile.get("before_load") or profile.get("mcp_servers"):
            raise RuntimeError("Unexpected engine profile.")
        selected = self.profile.name
        started = tuned(profile)
        self.spare = self.leaves(started)
        if section := vision.section(profile):
            started = {**started,"vision":section}
        if started != profile:
            # The installed profile stays as it is. Core starts the engine from a copy that adds the image reader and is set for speed.
            raw = json.dumps(started,ensure_ascii=False,indent=1).encode()
            copy = self.folder/"engine"/self.profile.name
            copy.parent.mkdir(exist_ok=True)
            copy.write_bytes(raw)
            selected = str(copy.resolve())
        args = ["--engine","strata","--config",selected,"--host","127.0.0.1",
                "--port",str(self.port),"--offline","--owner-fd","0","--shutdown-timeout","5"]
        nonce = secrets.token_bytes(32)
        encoded = json.dumps(args, separators=(",",":"),ensure_ascii=False).encode()
        mac = hmac.new(nonce, b"strata-owned-launch-v1\0", hashlib.sha256)
        for block in (raw, encoded):
            mac.update(len(block).to_bytes(8,"big"))
            mac.update(block)
        env = {k:v for k,v in os.environ.items() if k.upper() in {
            "SYSTEMROOT","WINDIR","LOCALAPPDATA","APPDATA","USERPROFILE","TEMP","TMP","PROGRAMDATA",
            "PROGRAMFILES","PROGRAMFILES(X86)","NUMBER_OF_PROCESSORS","PROCESSOR_ARCHITECTURE","COMSPEC"}}
        path = str(Path(env["SYSTEMROOT"])/"System32")
        if (started.get("vision") or {}).get("gpu") and (libraries := vision.libraries(profile)):
            path += os.pathsep + str(libraries)
        env.update(PATH=path, STRATA_OWNER_ATTEST_KEY=nonce.hex(),
                   STRATA_API_KEY=self.key, STRATA_OFFLINE="1", STRATA_NO_ACQUIRE="1", HF_HUB_OFFLINE="1")
        with (self.folder/"engine.log").open("wb") as log:
            self.process = await asyncio.create_subprocess_exec(
                str(self.python), "-I","-B","-u","serve/server.py", *args, cwd=self.terminal, env=env,
                stdin=asyncio.subprocess.PIPE, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            async with httpx.AsyncClient(trust_env=False,timeout=3) as client, asyncio.timeout(240):
                while self.process.returncode is None:
                    await asyncio.sleep(.5)
                    try:
                        health = await client.get(self.url[:-3]+"/health")
                        if not health.is_success or not health.json().get("loaded"):
                            continue
                        proof = await client.get(self.url+"/telemetry",headers={"Authorization":"Bearer "+self.key})
                        token = proof.json().get("instance",{}).get("launch_attestation","")
                        if not hmac.compare_digest(token,mac.hexdigest()):
                            raise RuntimeError("Engine ownership check failed.")
                        if health.json()["model"]!=profile["model_name"]:
                            raise RuntimeError("Loaded model does not match the selected profile.")
                        vision.fast = bool((started.get("vision") or {}).get("gpu")) and b"pictures are read on the CPU" not in (self.folder/"engine.log").read_bytes()
                        return health.json()
                    except httpx.RequestError:
                        continue
                raise RuntimeError("PolyStrata exited during startup. Check engine.log.")
        except BaseException:
            await self.stop()
            raise

    async def stop(self):
        process, vision.fast = self.process, False
        if process:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(),20)
            except TimeoutError:
                if process.returncode is None:
                    process.kill()
                await process.wait()
            self.process = None


def home(folder=None):
    """Where PolyStrata is kept. An update lies in a folder of its own next to the old one, so the newest release that Core knows is taken.
    The folder around them had another name before."""
    found = []
    for place in [(folder or Path.home())/name for name in ("Core", "AI Harness")]:
        with suppress(OSError):
            found += sorted(path/"terminal" for path in place.glob("PolyStrata*") if (path/"terminal/serve/server.py").is_file())
    servers = [server for server, _ in RELEASES]
    def age(terminal):
        with suppress(OSError, ValueError):
            return servers.index(digest(terminal/"serve/server.py"))
        return len(servers)
    return min(found, key=age) if found else Path.home()/"Core/PolyStrata/terminal"


class Manager:
    """Only manage the configured local installation when the default port is vacant."""
    def __init__(self, folder, terminal=None, engines=engines):
        self.engines = engines
        self.folder = Path(folder)
        self.terminal = terminal or home()
        self.engine = None
        self.allocation = None
        self.task = None
        self.state = "external"
        self.detail = ""
        self.notice = ""
        self.fallback = None
        self.lock = asyncio.Lock()
        self.active = 0                  # requests the engine works on
        self.quiet = monotonic()         # since when it has none
        self.renewing = None             # an event while the engine starts again
        self.renewal = None
        self.watcher = None
        self.room = 0                    # MiB a new start would gain, once that has lasted
        self.tight = False               # whether other programs need more than the engine left free, once that has lasted
        self.seen = []
        self.rest = 0.                   # no new start before this time
        self.hold = lambda: False        # whether a pause would disturb, as in Pilot
        self.renewed = lambda: None      # after a new start in a quiet moment

    def pending(self):
        return self.state in ("loading","restarting")

    async def start(self, store):
        from .contracts import ProviderConfig
        from .engine_profiles import FALLBACK_CONTEXT, add_large, config_filename, SUPPORTED_PROFILES as PROFILES
        if store.provider()==own_engine.OWN and os.getenv("CORE_MANAGED")!="0":
            self.allocation, self.notice, self.fallback = None, "", None
            self.begin(own_engine.FileEngine(self.folder,own_engine.load(self.folder)))
            return
        if (os.getenv("CORE_MANAGED")=="0" or store.provider()!=ProviderConfig() or
                os.getenv("WORKBENCH_PROVIDER_API_KEY") or not self.terminal.is_dir()):
            return
        with socket.socket() as probe:
            probe.settimeout(.3)
            if probe.connect_ex(("127.0.0.1",8080)) == 0:
                return
        self.allocation, self.notice = None, ""
        await asyncio.to_thread(add_large, self.terminal)
        allocation = store.engine_context()
        if allocation not in PROFILES:
            self.state, self.detail = "failed","No installed profile matches this allocation. Choose a supported engine."
            return
        smaller = config_filename(FALLBACK_CONTEXT)
        self.fallback = smaller if allocation > FALLBACK_CONTEXT and (self.terminal/smaller).is_file() else None
        self.begin(Engine(self.terminal,config_filename(allocation),self.folder))

    def begin(self, engine):
        self.engine = engine
        self.state = "loading"
        self.room, self.tight, self.seen, self.rest, self.spilled = 0, False, [], 0., 0
        self.task = asyncio.create_task(self.monitor())
        self.watcher = asyncio.create_task(self.look())

    # More or less VRAM while it runs --------------------------------------------------------------------------------------
    # The engine's own cache can grow later, but that growth ended up in system memory on Windows, which made it slower. It never gives back
    # what it claimed. A new start does both: it claims what is free then, and computes the experts that have no room from system memory.

    async def look(self):
        while True:
            await asyncio.sleep(LOOK)
            with suppress(OSError):
                await self.measure()
                if self.wanted() and monotonic()-self.quiet > 3:
                    await self.renew()
                    self.renewed()

    async def measure(self):
        """What a new start would change. It counts once it has lasted, so a program that closes and opens again changes nothing."""
        spare = getattr(self.engine,"spare",None) if self.engine and self.state=="ready" and not self.renewing else None
        found = await asyncio.to_thread(self.usage) if spare is not None else None
        self.seen = [*self.seen[-(LASTING-1):], found.free] if found else []
        lasted = len(self.seen)==LASTING
        self.room = max(0, min(self.seen)-spare) if lasted else 0
        self.spilled = self.spilled+1 if found and found.outside >= SPILLED else 0
        self.tight = lasted and (max(self.seen) < TIGHT or self.spilled >= LASTING)

    def usage(self):
        found = running()
        return graphics.use(found[0]) if len(found)==1 else None

    def wanted(self):
        return (self.room >= WORTH or self.tight) and self.state=="ready" and not self.active and not self.renewing and monotonic() >= self.rest and not self.hold()

    async def renew(self):
        """Starts the engine again at the same address with the same key. A task that runs only waits between two of its steps."""
        if not self.renewing:
            self.renewing = asyncio.Event()
            self.renewal = asyncio.create_task(self.start_again())
        await self.renewing.wait()

    async def start_again(self):
        engine, done, tight = self.engine, self.renewing, self.tight
        try:
            before = await asyncio.to_thread(self.usage)
            await engine.stop()
            await settled()
            await engine.launch()
            after = await asyncio.to_thread(self.usage)
            gained = (before.own-after.own if tight else after.own-before.own) if before and after else 0
            # Without a real gain it would only cost time again.
            self.rest = monotonic()+(REST if gained >= (TIGHT if tight else WORTH/2) else 3600)
        except Exception:
            # The monitor sees that no engine runs and starts it the usual way. Requests wait for that.
            self.rest, self.state = monotonic()+3600, "restarting"
        finally:
            self.room, self.tight, self.seen, self.quiet, self.renewing, self.spilled = 0, False, [], monotonic(), None, 0
            done.set()

    @asynccontextmanager
    async def turn(self, writes):
        """Around every request to the engine. Before one that writes, the engine takes VRAM that came free, or gives some back."""
        if writes and self.wanted():
            await self.renew()
        while self.renewing:
            await self.renewing.wait()
        while self.pending():
            await asyncio.sleep(.2)
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1
            self.quiet = monotonic()

    async def ended(self):
        """Returns when the engine stops by itself, not when Core starts it again."""
        while self.engine.process is not None:
            await self.engine.process.wait()
            if not self.renewing:
                return
            await self.renewing.wait()

    async def monitor(self):
        """A size that cannot load must not leave Core without a model, or without a way to choose another size."""
        await self.watch()
        if self.state=="failed" and self.allocation is None and self.fallback:
            smaller, self.fallback = self.fallback, None
            await self.engine.stop()
            self.engine = Engine(self.terminal,smaller,self.folder)
            self.notice = "The larger context did not load, so Core is using 32K. Free some memory, then choose it again."
            await self.watch()

    async def watch(self):
        try:
            for attempt in range(2):
                self.state = "restarting" if attempt else "loading"
                self.detail = "Restarting local inference…" if attempt else "Loading local model… Your chats are available."
                if self.engine.own:
                    self.detail = self.detail.replace("local model","your model")
                    health=await self.engine.launch()
                    self.allocation,self.notice=health["max_context"],self.engine.note
                    self.state,self.detail="ready",""
                    await self.ended()
                    await self.engine.stop()
                    continue
                if not self.engine.profile.is_file():
                    self.state,self.detail="failed","The local model profile is missing. Check the PolyStrata installation."
                    return
                cfg=json.loads(self.engine.profile.read_bytes())
                args=cfg["args"]
                model=Path(args[args.index("--model")+1])
                if not model.is_file() or ("00001-of-00002" in model.name and not model.with_name(
                        model.name.replace("00001-of-00002","00002-of-00002")).is_file()):
                    self.state,self.detail="failed",(
                        "Core cannot reach the model from here, because an installer opened it. Close Core and open it from the Start menu." if system.linkless() else
                        "A model file is missing. Core looked for " + str(model) + (" and its second part." if "00001-of-00002" in model.name else "."))
                    return
                if not Path(cfg["exe"]).is_file():
                    self.state,self.detail="failed","Local inference executable is missing. Restore the HIP package."
                    return
                if await asyncio.to_thread(self.engines):
                    self.detail="Qwen is already loaded by another program, such as a second Core window. Close that one, and it loads here."
                    while await asyncio.to_thread(self.engines):
                        await asyncio.sleep(1)
                    self.detail="Loading local model… Your chats are available."
                await settled()
                health=await self.engine.launch()
                self.allocation=health["max_context"]
                self.state,self.detail="ready",""
                await self.ended()
                await self.engine.stop()
            self.state,self.detail="failed","Local inference stopped twice. Check engine.log and available GPU memory."
        except Exception as error:
            self.state="failed"
            self.detail=str(error) if isinstance(error,AppError) else f"Local inference could not start ({type(error).__name__}). Check engine.log and free memory, then retry."

    def choices(self):
        if self.engine and self.engine.own:
            try:
                limit = own_engine.longest(own_engine.facts(Path(self.engine.choice.model)))
            except (OSError, ValueError):
                limit = None
            return sorted({size for size in own_engine.CONTEXTS if not limit or size<=limit} | ({self.allocation} if self.allocation else set()))
        from .engine_profiles import SUPPORTED_PROFILES as PROFILES, config_filename
        return [tokens for tokens in PROFILES if (self.terminal/config_filename(tokens)).is_file()]

    async def change(self, tokens, reload=False):
        from .engine_profiles import config_filename
        if self.state!="ready" or tokens not in self.choices():
            raise AppError("Select an installed profile while local inference is ready.",422)
        if self.allocation==tokens and not reload:
            return
        previous=self.allocation
        own=self.engine.choice if self.engine.own else None
        self.notice=""

        async def replace(target):
            await self.close()
            self.begin(own_engine.FileEngine(self.folder,own.model_copy(update={"context":target})) if own else
                       Engine(self.terminal,config_filename(target),self.folder))
            while self.pending():
                await asyncio.sleep(.2)
            return self.state=="ready" and self.allocation==target

        if not await replace(tokens):
            restored=await replace(previous)
            raise AppError("Model reload failed. "+("Previous profile restored." if restored else
                           "Restore the previous installation and check the model files."),502)
        if own:
            await asyncio.to_thread(own_engine.save,self.folder,self.engine.choice)

    async def close(self):
        async with self.lock:
            tasks=[task for task in (self.watcher,self.renewal,self.task) if task]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            self.watcher=self.renewal=self.task=None
            if self.engine:
                await self.engine.stop()
            self.engine=None
            self.state,self.detail="external",""

    def route(self, client, config, factory):
        from .contracts import ProviderConfig
        if self.state=="external" or config != (own_engine.OWN if self.engine and self.engine.own else ProviderConfig()):
            return None
        if self.state!="ready":
            raise AppError(self.detail or "Starting local inference…",503)
        provider=factory(client,ProviderConfig(kind=config.kind,base_url=self.engine.url),self.engine.key)
        if hasattr(provider,"turn"):
            provider.turn=self.turn
        return provider
