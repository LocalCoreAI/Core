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
import httpx

from . import own_engine, system, vision
from .contracts import AppError
from .engine_profiles import tuned


def engines() -> int:
    """How many PolyStrata engines run on this PC. A second one would find no VRAM and crawl in system RAM until it is closed."""
    if os.name != "nt":
        return 0
    import ctypes as c
    from ctypes import wintypes as w

    class Entry(c.Structure):
        _fields_ = [("size",w.DWORD),("usage",w.DWORD),("pid",w.DWORD),("heap",c.c_size_t),("module",w.DWORD),("threads",w.DWORD),
                    ("parent",w.DWORD),("priority",w.LONG),("flags",w.DWORD),("name",w.WCHAR*260)]
    kernel = c.WinDLL("kernel32")
    kernel.CreateToolhelp32Snapshot.restype = c.c_void_p
    shot = kernel.CreateToolhelp32Snapshot(2,0)
    if shot in (None,c.c_void_p(-1).value):
        return 0
    entry, count = Entry(size=c.sizeof(Entry)), 0
    try:
        more = kernel.Process32FirstW(c.c_void_p(shot),c.byref(entry))
        while more:
            count += entry.name.lower()=="strata-poly.exe"
            more = kernel.Process32NextW(c.c_void_p(shot),c.byref(entry))
    finally:
        kernel.CloseHandle(c.c_void_p(shot))
    return count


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

    async def launch(self):
        if self.process is not None:
            raise RuntimeError("The managed engine already has an owner.")
        entry = self.terminal/"serve/server.py"
        binary = self.terminal/"engine-poly/strata-poly.exe"
        def digest(path):
            with path.open("rb") as source:
                return hashlib.file_digest(source,"sha256").hexdigest()
        if (await asyncio.to_thread(digest,entry)!="2663953ddb6a8ea186cd79e4fb3c64d9fa4cb09dfe2d79f9cefc00e0c82851d1" or
            await asyncio.to_thread(digest,binary)!="7f338ab8fceff2ae838de04e86e24ea81f2c29c936b7b25c83cacd4edf5ca3c2"):
            raise RuntimeError("PolyStrata installation changed.")
        raw = self.profile.read_bytes()
        profile = json.loads(raw)
        if Path(profile["exe"]).resolve()!=binary or profile.get("before_load") or profile.get("mcp_servers"):
            raise RuntimeError("Unexpected engine profile.")
        selected = self.profile.name
        started = tuned(profile)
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


def home():
    """Where PolyStrata is kept. The folder had another name before."""
    places = [Path.home()/name/"PolyStrata/terminal" for name in ("Core", "AI Harness")]
    return next((place for place in places if place.is_dir()), places[0])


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
        self.task = asyncio.create_task(self.monitor())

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
                    await self.engine.process.wait()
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
                    # Windows takes a moment to give the VRAM back.
                    await asyncio.sleep(2)
                    self.detail="Loading local model… Your chats are available."
                health=await self.engine.launch()
                self.allocation=health["max_context"]
                self.state,self.detail="ready",""
                await self.engine.process.wait()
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
            if self.task:
                self.task.cancel()
                await asyncio.gather(self.task,return_exceptions=True)
                self.task=None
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
        return factory(client,ProviderConfig(kind=config.kind,base_url=self.engine.url),self.engine.key)
