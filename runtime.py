"""Core private service supervisor for Windows."""
import asyncio
import ctypes
import msvcrt
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import uvicorn
from backend.upgrade import upgrade


async def run(data, checking=False):
    db = data / 'core.sqlite3'
    legacy = next((folder / 'Barnum' / '.data' / 'workbench.sqlite3'
                   for folder in (ROOT.parent, Path.home() / 'AI Harness')
                   if (folder / 'Barnum' / '.data' / 'workbench.sqlite3').is_file()), None)
    if not db.exists() and legacy and not os.getenv('CORE_DATA'):
        upgrade(db, legacy)
        old = data.parent / 'Barnum' / 'desktop-7331.json'
        if old.is_file() and not (data/'desktop-7342.json').exists():
            shutil.copyfile(old, data/'desktop-7342.json')
    else:
        upgrade(db)
    os.environ['WORKBENCH_DB'] = str(db)
    os.environ['CORE_SESSION'] = secrets.token_urlsafe(32)
    from backend.network import enforce
    from backend.mcp import configured
    from backend.tools import REGISTRY, ToolRegistry
    from backend.app import create_app
    mode = os.environ.get("CORE_NETWORK", "local-first")
    try:
        stored = json.loads((data / 'desktop-7342.json').read_text(encoding='utf8')).get("network_mode")
        if stored is not None:
            mode = stored
    except (OSError, ValueError, AttributeError):
        pass
    mode = mode if mode in ("connected","local-first") else "offline"
    os.environ["CORE_NETWORK"] = mode
    connector = configured(data, mode=="connected")
    enforce(mode)
    extra = [connector] if connector else []
    registry = ToolRegistry((*REGISTRY.tools.values(),*extra))
    from backend.managed import Manager
    app = create_app(registry=registry,manager=Manager(data))
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(('127.0.0.1', 0))
        os.environ['WORKBENCH_DESKTOP_URL'] = 'http://127.0.0.1:' + str(listener.getsockname()[1])
        config = uvicorn.Config(app, access_log=False, log_config=None, ws='none', timeout_graceful_shutdown=4)
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Service failed")
                await asyncio.sleep(.02)
            env = {k:v for k,v in os.environ.items() if k not in ('WORKBENCH_PROVIDER_API_KEY','CORE_MCP_TOKEN')}
            try:
                gpu = json.loads((data / 'desktop-7342.json').read_text(encoding='utf8')).get("gpu") is True
            except (OSError, ValueError, AttributeError):
                gpu = False
            if not gpu:
                env.setdefault('ICED_BACKEND', 'tiny-skia')
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as prefs:
                    env['CORE_LIGHT'] = str(winreg.QueryValueEx(prefs, 'AppsUseLightTheme')[0])
            except OSError:
                pass
            env['CORE_HOUR'] = str(time.localtime().tm_hour)
            env["CORE_OWNER_PIPE"]="1"
            if checking:
                import httpx
                from backend.sandbox import run_python
                async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
                    response=await client.get(env["WORKBENCH_DESKTOP_URL"]+"/api/health")
                    if response.status_code!=401:
                        raise RuntimeError("Authentication check failed")
                result=await run_python({"check.py":"import os,sys\nassert not os.environ and sys.platform=='wasi'\nprint(7*6)"},"check.py",[])
                if result.exit_code or result.stdout.strip()!="42":
                    raise RuntimeError("Isolated worker check failed")
                native=await asyncio.create_subprocess_exec(str(ROOT/"Core.exe"),"--check-client",env=env,cwd=ROOT)
                try:
                    if await asyncio.wait_for(native.wait(),15):
                        raise RuntimeError("Native client check failed")
                finally:
                    if native.returncode is None:
                        native.kill()
                        await native.wait()
                return
            for _ in range(2):
                ui = await asyncio.create_subprocess_exec(str(ROOT/'Core.exe'), env=env, cwd=ROOT, stdin=asyncio.subprocess.PIPE)
                waiter=asyncio.create_task(ui.wait())
                await asyncio.wait((task,waiter),return_when=asyncio.FIRST_COMPLETED)
                if task.done():
                    ui.stdin.close()
                    await waiter
                    raise RuntimeError("Core service terminated unexpectedly.")
                if waiter.result()==0:
                    break
                record(data, f"window closed with code {waiter.result() & 0xffffffff:#x}")
        finally:
            server.should_exit = True
            await task


def record(data, what, exc=None):
    """Adds a crash to the log. Only places in the code, because a message can hold words from a chat."""
    import traceback
    from backend import __version__ as version
    lines = [f"[{int(time.time())}] {what} · Core {version}"]
    if exc is not None:
        lines += [f"  {type(exc).__name__}"] + [f"  {Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_tb(exc.__traceback__)[-12:]]
    try:
        path = Path(data)/"crash.log"
        if path.exists() and path.stat().st_size > 200*1024:
            path.unlink()
        with path.open("a", encoding="utf8") as log:
            log.write("\n".join(lines)+"\n")
    except OSError:
        pass


def main():
    data = Path(os.environ.get('CORE_DATA', Path(os.environ['LOCALAPPDATA']) / 'Core'))
    data.mkdir(parents=True, exist_ok=True)
    with (data/'instance.lock').open('a+b') as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            ctypes.windll.user32.MessageBoxW(None, 'Close the existing Core session first.', 'Core', 48)
            return
        try:
            asyncio.run(run(data))
        except Exception as exc:
            record(data, "service", exc)
            raise


if __name__ == '__main__':
    if sys.argv[1:]==["--check-install"]:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="core-check-") as scratch:
            for key in tuple(os.environ):
                if key.startswith(("CORE_", "WORKBENCH_")):
                    del os.environ[key]
            os.environ.update(CORE_DATA=scratch,CORE_MANAGED="0")
            asyncio.run(run(Path(scratch),checking=True))
        sys.exit(0)
    try:
        main()
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, f'Core startup failed ({type(exc).__name__}). Check free space and the data directory. Keep your backup.', 'Core', 16)
        sys.exit(2)
