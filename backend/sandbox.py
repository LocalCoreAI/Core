"""Single-use WASI guest by default. Docker remains an explicit alternative."""
import asyncio
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .contracts import Contract
from .system import QUIET
from .tool_registry import ToolFailure, compact

DOCKER = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker/Docker/resources/bin/docker.exe"
ENDPOINT = "npipe:////./pipe/dockerDesktopLinuxEngine"
IMAGE = "docker.io/library/python@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7"
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}\Z")
UNAVAILABLE = "Python checks are unavailable. Start Docker Desktop and make sure Core’s Python image is installed."
WORKER = Path(__file__).with_name("sandbox_worker.py").read_text(encoding="utf-8")


class SandboxResult(Contract):
    exit_code: int
    stdout: str
    stderr: str
    truncated: bool
    artifacts: dict[str, str]
    omitted_artifacts: list[str]
    exception: str | None = None


async def _invoke(config: str, *args: str, data: bytes | None = None, limit: int = 32768):
    # Avoid Docker context, client proxy configuration and inherited credentials.
    flags = 0x08000000 if os.name == "nt" else 0
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ}
    launch = asyncio.create_task(asyncio.create_subprocess_exec(
        str(DOCKER), "--config", config, "--host", ENDPOINT, *args,
        stdin=asyncio.subprocess.PIPE if data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, creationflags=flags,
    ))

    async def read(pipe):
        result = bytearray()
        while chunk := await pipe.read(4096):
            result.extend(chunk)
            if len(result) > limit:
                raise ToolFailure("output_limit", "The sandbox exceeded its output limit.")
        return bytes(result)

    async def send():
        if data is not None:
            try:
                process.stdin.write(data)
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()

    process = None
    tasks = []
    try:
        process = await asyncio.shield(launch)
        tasks = [asyncio.create_task(coro) for coro in (send(), read(process.stdout), read(process.stderr))]
        _, stdout, stderr = await asyncio.gather(*tasks)
        return await process.wait(), stdout, stderr
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if process is None:
            try:
                process = await launch
            except OSError:
                pass
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


async def docker_availability() -> str | None:
    if os.name != "nt" or not DOCKER.is_file():
        return "Core requires Docker Desktop for Windows with Linux containers."
    try:
        with TemporaryDirectory(prefix="barnum-docker-") as config:
            async with asyncio.timeout(5):
                rc, output, _ = await _invoke(config, "info", "--format",
                    "{{.OSType}} {{.CgroupVersion}} {{.MemoryLimit}} {{.SwapLimit}} {{.CPUCfsQuota}} {{.PidsLimit}}")
                if rc or output.strip() != b"linux 2 true true true true":
                    return "Docker Desktop must provide Linux cgroups with CPU, memory, swap and PID limits."
                rc, _, _ = await _invoke(config, "image", "inspect", IMAGE)
                return UNAVAILABLE if rc else None
    except (OSError, TimeoutError, ToolFailure):
        return UNAVAILABLE


async def run_docker(files: dict[str, str], entry: str, artifacts: list[str]) -> SandboxResult:
    if os.name != "nt" or not DOCKER.is_file():
        raise ToolFailure("sandbox_unavailable", UNAVAILABLE)
    if entry not in files or any(not FILE_NAME.fullmatch(name) for name in (*files, *artifacts)):
        raise ToolFailure("invalid_arguments", "Use simple filenames within the temporary workspace.")
    data = compact({"files": files, "entry": entry, "artifacts": artifacts}).encode("utf-8")
    if len(data) > 80_000:
        raise ToolFailure("input_limit", "The sandbox input exceeds its size limit.")
    name = "core-python-" + uuid4().hex
    with TemporaryDirectory(prefix="barnum-docker-") as config:
        try:
            async with asyncio.timeout(23):
                code, output, _ = await _invoke(
                    config, "run", "--rm", "--interactive", "--name", name,
                    "--runtime=runc", "--pull=never", "--network=none", "--ipc=none",
                    "--cgroupns=private", "--read-only", "--cap-drop=ALL",
                    "--security-opt=no-new-privileges", "--security-opt=seccomp=builtin",
                    "--memory=128m", "--memory-swap=128m", "--cpus=1", "--pids-limit=32",
                    "--user=65534:65534", "--log-driver=none",
                    "--tmpfs=/scratch:rw,nosuid,nodev,noexec,size=8m,mode=1777",
                    "--entrypoint=/usr/bin/timeout", IMAGE, "--kill-after=1s", "18s",
                    "/usr/local/bin/python", "-I", "-B", "-c", WORKER, data=data, limit=65536,
                )
            if code == 124:
                raise ToolFailure("timeout", "Python exceeded the 18s sandbox execution limit.")
            if code == 137:
                raise ToolFailure("sandbox_limit", "The sandbox reached its time or memory limit.")
            if code:
                raise ToolFailure("sandbox_unavailable" if code == 125 else "sandbox_failed",
                                  UNAVAILABLE if code == 125 else "The sandbox could not complete the run.")
            result = SandboxResult.model_validate_json(output, strict=True)
            if result.exit_code and result.stderr:
                result.exception = result.stderr.rstrip().splitlines()[-1][:240]
            return result
        except TimeoutError:
            raise ToolFailure("timeout", "The Docker command exceeded its 23s time limit.") from None
        except (OSError, ValueError):
            raise ToolFailure("sandbox_failed", "The sandbox returned no valid execution result.") from None
        finally:
            # --rm and the in-container watchdog also cover a detached or lost CLI.
            try:
                async with asyncio.timeout(3):
                    await _invoke(config, "rm", "--force", name)
            except (TimeoutError, OSError, ToolFailure):
                pass



def wasi_installed():
    root=Path(__file__).resolve().parents[1]
    assets=root/"isolation"
    if not assets.is_dir():
        assets=root/"build"
    return os.name=="nt" and (assets/"wasi/python.wasm").is_file() and (
        assets/"worker/wasmtime/win32-x86_64/_wasmtime.dll").is_file()


async def availability():
    if os.getenv("CORE_PYTHON")=="docker":
        return await docker_availability()
    if not wasi_installed():
        return "Isolated Python is missing. Extract the complete Core bundle, including isolation."
    return None


async def run_python(files: dict[str,str], entry: str, artifacts: list[str]) -> SandboxResult:
    if os.getenv("CORE_PYTHON")=="docker":
        return await run_docker(files,entry,artifacts)
    if not wasi_installed():
        raise ToolFailure("sandbox_unavailable","The isolated Python runtime is missing.")
    if entry not in files or any(not FILE_NAME.fullmatch(name) for name in (*files,*artifacts)):
        raise ToolFailure("invalid_arguments","Use simple filenames within the temporary workspace.")
    data=compact(dict(files=files,entry=entry,artifacts=artifacts)).encode()
    if len(data)>80000 or len(files)>64 or len(artifacts)>16:
        raise ToolFailure("input_limit","Workspace exceeds the sandbox input limit.")
    import sys
    worker=Path(__file__).with_name("wasi_worker.py").resolve()
    launch=asyncio.create_task(asyncio.create_subprocess_exec(
        sys.executable,"-I","-B",str(worker),cwd=worker.parent,creationflags=QUIET,
        close_fds=True,env={"SystemRoot":os.environ["SystemRoot"],"RAYON_NUM_THREADS":"3"},
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL))
    child=None
    try:
        child=await asyncio.shield(launch)
        output,_=await asyncio.wait_for(child.communicate(data),18)
        if child.returncode in (73,74):
            raise ToolFailure("sandbox_limit","Output limit reached." if child.returncode==73
                              else "WebAssembly stopped at a trap or resource limit.")
        if child.returncode or len(output)>600000:
            raise ToolFailure("sandbox_failed","Isolated worker stopped. Check runtime files and resource limits.")
        result=SandboxResult.model_validate_json(output,strict=True)
        if result.exit_code and result.stderr:
            result.exception=result.stderr.rstrip().splitlines()[-1][:240]
        return result
    except TimeoutError:
        raise ToolFailure("timeout","Python exceeded its 18 second limit.") from None
    except (OSError,ValueError):
        raise ToolFailure("sandbox_failed","The isolated worker could not complete.") from None
    finally:
        if child is None:
            try:
                child=await launch
            except OSError:
                pass
        if child and child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
            await child.wait()
