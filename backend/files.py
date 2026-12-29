"""Files a person attaches. Each one is read once, in a separate limited process, and kept as text with its places."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from uuid import UUID, uuid4
import zlib

from fastapi import Request

from .contracts import AppError, FileRef

LIMIT = 60 * 1024 * 1024
CHAT_FILES, CHAT_TEXT = 40, 12_000_000
SCAN_PAGES = 40
READ_SECONDS = 75
KINDS = {"pdf": "pdf", "docx": "word", "docm": "word", "xlsx": "excel", "xlsm": "excel", "pptx": "slides", "csv": "table", "tsv": "table",
         "md": "markdown", "markdown": "markdown"}
OLD = {"doc": ".docx", "xls": ".xlsx", "ppt": ".pptx", "odt": ".docx", "ods": ".xlsx", "rtf": ".docx"}
BINARY = frozenset("exe dll msi zip 7z rar gz tar iso bin safetensors gguf mp4 mov avi mkv mp3 m4a flac ogg aac wma sqlite db pyc".split())
reading = asyncio.Semaphore(2)


def packages() -> str:
    """Where the PDF library is. The worker runs isolated, so it has to be told."""
    from importlib.util import find_spec
    spec = find_spec("pypdfium2")
    return str(Path(spec.origin).parent.parent) if spec and spec.origin else "-"


async def worker(kind: str, data: bytes, *extra: str) -> dict:
    script = Path(__file__).with_name("file_worker.py").resolve()
    env = {key: os.environ[key] for key in ("SystemRoot", "TEMP", "TMP") if key in os.environ}
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-B", str(script), kind, packages(), *extra, cwd=script.parent, env=env,
        creationflags=0x08000000 | 0x4000 if os.name == "nt" else 0,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        output, _ = await asyncio.wait_for(child.communicate(data), READ_SECONDS)
        result = json.loads(output) if child.returncode == 0 else dict(error="Core could not read this file. It may be damaged or need too much memory.")
    except TimeoutError:
        result = dict(error="This file takes too long to read. Split it into smaller files.")
    except ValueError:
        result = dict(error="Core could not read this file.")
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    if "error" in result:
        raise AppError(result["error"], 422)
    return result


# Windows' own text recognition, for scanned pages. Reads the pictures the worker made and nothing else.
OCR = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Wait-Op($op, $type) { $task=$asTask.MakeGenericMethod($type).Invoke($null,@($op)); if (!$task.Wait(15000)) {throw 'Timeout'}; $task.Result }
$engine=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]::TryCreateFromUserProfileLanguages()
if (!$engine) {exit 3}
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime],[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$out=@{}
foreach ($item in Get-ChildItem -LiteralPath $env:CORE_OCR_FOLDER -Filter *.png) {
  $file=Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($item.FullName)) ([Windows.Storage.StorageFile])
  $stream=Wait-Op ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime])
  $decoder=Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bitmap=Wait-Op ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,[Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime])
  $result=Wait-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
  $out[$item.BaseName]=(($result.Lines | ForEach-Object { $_.Text }) -join "`n")
  $stream.Dispose()
}
[Console]::Write((ConvertTo-Json $out -Compress))
"""


async def recognise(data: bytes, pages: list[int]) -> dict[int, str]:
    if os.name != "nt":
        return {}
    with tempfile.TemporaryDirectory(prefix="core-scan-") as folder:
        await worker("pdf", data, "render", folder, ",".join(map(str, pages)))
        root = Path(os.environ["SystemRoot"])
        child = await asyncio.create_subprocess_exec(
            str(root / "System32/WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", OCR,
            env={**os.environ, "CORE_OCR_FOLDER": folder}, creationflags=0x08000000 | 0x4000,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            output, _ = await asyncio.wait_for(child.communicate(), READ_SECONDS)
            found = json.loads(output.decode("utf-8", "replace") or "{}") if child.returncode == 0 else {}
        except (TimeoutError, ValueError):
            found = {}
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()
    return {int(page): text.strip() for page, text in found.items() if isinstance(text, str) and text.strip()}


async def listened(data: bytes, speech) -> dict:
    """The transcript of a recording, with the time of each phrase."""
    if speech is None or not speech.installed():
        raise AppError("Core needs speech recognition to read audio. Download it in Settings → Voice, then attach the file again.", 409)
    found = await speech.transcribe(data)
    text, places = "", []
    for at, phrase in found["phrases"]:
        label = f"{int(at) // 60}:{int(at) % 60:02d}"
        places.append([label, len(text)])
        text += f"[{label}] {phrase}\n"
    if not text:
        raise AppError("No speech was heard in this recording.", 422)
    return dict(text=text, places=places, note="transcribed on this PC, which can mishear words")


async def understand(name: str, data: bytes, speech=None) -> dict:
    """Text, places and tables of a file, plus a note about anything that could not be read."""
    ending = name.rpartition(".")[2].lower() if "." in name else ""
    if ending in OLD:
        raise AppError(f"Core cannot read .{ending} files. Save it as {OLD[ending]} and attach that.", 415)
    if ending in BINARY:
        hint = " Save it as a 16-bit WAV file, then attach that." if ending in ("mp3", "m4a", "flac", "ogg", "aac", "wma") else ""
        raise AppError(f"Core cannot read .{ending} files.{hint}", 415)
    if not data:
        raise AppError("This file is empty.", 422)
    if ending == "wav":
        return await listened(data, speech)
    result = await worker(KINDS.get(ending, "text"), data)
    notes = []
    if scanned := result.get("scanned"):
        found = await recognise(data, scanned[:SCAN_PAGES])
        body, places, shift = result["text"], result["places"], 0
        for place in places:
            place[1] += shift
            number = int(place[0].rpartition(" ")[2])
            if text := found.get(number):
                at = place[1] + len(f"[Page {number}]\n")
                body, shift = f"{body[:at]}{text}\n{body[at:]}", shift + len(text) + 1
        result["text"] = body
        blank = len(scanned) - len(found)
        if found:
            notes.append(f"{len(found)} scanned page{'s' * (len(found) != 1)} read by text recognition, which can misread characters")
        if blank:
            notes.append(f"{blank} page{'s' * (blank != 1)} without readable text")
    if result.get("cut"):
        notes.append("only the first part was kept because the file is very large")
    if not re.sub(r"\[Page \d+\]|\s", "", result["text"]):
        raise AppError("No readable text was found in this file.", 422)
    result["note"] = ", ".join(notes)
    return result


def pack(sheets) -> bytes:
    return zlib.compress(json.dumps(sheets, ensure_ascii=False).encode(), 3)


def references(store, chat: str, ids) -> tuple[FileRef, ...]:
    with store.connection() as db:
        found = {row["id"]: row for row in db.execute(
            f"SELECT id,name,info FROM knowledge WHERE kind='file' AND id IN ({','.join('?' * len(ids))}) AND (chat=? OR chat IS NULL)", [*map(str, ids), chat])}
    if any(str(key) not in found for key in ids):
        raise AppError("An attached file is no longer available. Attach it again.", 422)
    return tuple(FileRef(id=str(key), name=found[str(key)]["name"], pages=json.loads(found[str(key)]["info"]).get("pages")) for key in ids)


def routes(app, store, speech=None):
    from .store import now

    @app.post("/api/conversations/{chat}/files", status_code=201)
    async def add(chat: UUID, request: Request, name: str, shared: bool = False):
        name = re.sub(r"[/\\:\x00-\x1f]+", " ", name).strip()[:120] or "File"
        with store.connection() as db:
            project = store._row(db, str(chat))["project_id"]
        if shared and not project:
            raise AppError("Select a project before sharing files.", 422)
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > LIMIT:
                raise AppError("This file is too large. The limit is 60 MB.", 413)
        digest = hashlib.sha256(data).hexdigest()
        scope, owner = ("project_id", project) if shared else ("chat", str(chat))
        with store.connection() as db:
            same = db.execute(f"SELECT id,info FROM knowledge WHERE {scope}=? AND name=? AND json_extract(info,'$.sha256')=?", (owner, name, digest)).fetchone()
        if same:
            return dict(id=same["id"], name=name, info=json.loads(same["info"]), known=True)
        async with reading:
            found = await understand(name, bytes(data), speech)
        key, sheets = str(uuid4()), found.get("sheets") or []
        info = dict(sha256=digest, size=len(data), chars=len(found["text"]), places=found["places"], tables=len(sheets), added=now())
        info.update({key: found[key] for key in ("pages", "note") if found.get(key)})
        with store.connection() as db:
            count, size = db.execute(f"SELECT count(*),coalesce(sum(length(body)),0) FROM knowledge WHERE {scope}=?", (owner,)).fetchone()
            if count >= CHAT_FILES or size + len(found["text"]) > CHAT_TEXT:
                raise AppError("Remove a file first. This chat has reached its limit of 40 files or 12 million characters.", 422)
            db.execute("INSERT INTO knowledge(id,project_id,chat,kind,name,body,created,info) VALUES(?,?,?,'file',?,?,?,?)",
                       (key, project, None if shared else str(chat), name, found["text"], now(), json.dumps(info, ensure_ascii=False)))
            if sheets:
                db.execute("INSERT INTO sheets VALUES(?,?)", (key, pack(sheets)))
        return dict(id=key, name=name, info=info, known=False)
