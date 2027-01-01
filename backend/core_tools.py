"""What Core can do on this PC: read, search, change files and run commands.

Every path is resolved before anyone is asked about it, and again when it is used. Reading is free except for places that
hold secrets. Changes stay inside the chat's folder unless the user agrees. Commands ask unless the user turned that off."""
import asyncio
import ctypes
import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from difflib import unified_diff
from pathlib import Path
from time import monotonic, time
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BeforeValidator, Field

from . import system
from . import core_browser
from .contracts import AppError, Contract, ImageRef
from .core_context import WRITTEN
from .core_evidence import as_planned, problem_in
from .core_programs import MOST, Programs
from .core_files import SHOWN, Touched, Watch, only_reads
from .tool_registry import Tool, ToolContext, ToolFailure, ToolLimits
from .web_tools import WEB

PERMISSION = "core"
READ_CHARS = 24_000
READ_LINES = 400
FILE_BYTES = 10_000_000
SEARCH_BYTES = 1_500_000
WALK_SECONDS = 9
OUTPUT_HEAD, OUTPUT_TAIL = 5_000, 13_000
COMMAND_SECONDS, COMMAND_LIMIT = 120, 600
KEEP_BACKUPS = 30 * 86400
GONE = "gone"

# Folders full of generated or downloaded files. They are named in a listing, not opened.
BULK = {".git", "node_modules", "target", "__pycache__", ".venv", "venv", "env", "dist", "build", "out", ".next", ".idea", ".vs",
        ".gradle", ".cache", ".mypy_cache", ".pytest_cache", ".ruff_cache", "bin", "obj", "site-packages", "vendor", ".svn", ".hg"}
SECRET_FOLDERS = {".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", "credentials", "protect", "vault"}
SECRET_FILES = {".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", "credentials", "credentials.json", "login data", "cookies",
                "key4.db", "logins.json", "secrets.json", "web data", "local state"}
SECRET_NAMES = re.compile(r"\.env(?:\.(?!example$|sample$|template$).+)?|id_(?:rsa|dsa|ecdsa|ed25519)|.+\.(?:pem|key|pfx|p12|kdbx|ppk|jks)", re.I)
DEVICES = re.compile(r"(?i)(?:con|prn|aux|nul|conin\$|conout\$|com[0-9]|lpt[0-9])(?:\..*)?")


@dataclass
class Space:
    """Where one Core chat works and what it may do there."""
    folder: Path
    access: str
    data: Path                                          # Core's own files. Never written by a tool.
    backups: Path | None = None
    allowed: set = field(default_factory=set)           # Exact requests that the user allowed for the whole chat.
    seen: dict[str, str] = field(default_factory=dict)  # Files whose current text the model has read, by path.
    saved: dict[str, dict] = field(default_factory=dict)
    given: dict[str, tuple] = field(default_factory=dict)  # Lines that the model still has in its context, by path.
    watch: Watch | None = None                             # The folder around a command.

    @property
    def broad(self) -> bool:
        """A drive or a whole user profile is too much to change without asking."""
        home, folder = Path.home().resolve(), self.folder
        system = [Path(os.environ[name]).resolve() for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData") if os.environ.get(name)]
        return folder == Path(folder.anchor) or home.is_relative_to(folder) or any(folder.is_relative_to(place) or place.is_relative_to(folder) for place in system)

    def inside(self, path: Path) -> bool:
        return path.is_relative_to(self.folder)

    def name(self, path) -> str:
        path = Path(path)
        return path.relative_to(self.folder).as_posix() or "." if self.inside(path) else str(path)


def working_folder(value: str) -> Path:
    """The folder of a chat as the user typed or picked it."""
    path = Path(os.path.expandvars(value.strip().strip('"'))).expanduser()
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise AppError("Choose a folder on this PC.", 422)
    path = Path(os.path.realpath(path))
    if not path.is_dir():
        raise AppError("That folder does not exist.", 422)
    return path


def space_of(context: ToolContext) -> Space:
    return context.state["space"]


def locate(name: str, space: Space) -> Path:
    """The real file behind a name, after links. Network and device paths are refused."""
    name = os.path.expanduser(name.strip().strip('"').strip("'"))
    if not name or "\0" in name or name.startswith(("\\\\", "//")):
        raise ToolFailure("invalid_path", "Use a path on this PC.")
    path = Path(name)
    if path.drive and not path.is_absolute():
        raise ToolFailure("invalid_path", "Write the full path, such as C:\\folder\\file.txt.")
    path = path if path.is_absolute() else space.folder / path
    if any(":" in part or DEVICES.fullmatch(part.rstrip(" .")) for part in path.parts[1:]):
        raise ToolFailure("invalid_path", "That name is reserved by Windows.")
    path = Path(os.path.realpath(path))
    if str(path).startswith("\\\\"):
        raise ToolFailure("invalid_path", "Use a path on this PC. That one leads to a network or device.")
    return path


def secret(path: Path, space: Space) -> bool:
    """Places that hold keys, passwords or Core's own records."""
    parts = [part.lower() for part in path.parts[1:]]
    return bool(path.is_relative_to(space.data) or SECRET_FOLDERS & set(parts) or
                (parts and (parts[-1] in SECRET_FILES or SECRET_NAMES.fullmatch(parts[-1]))))


# Even with full access these ask: they destroy things outside the folder or work nobody saved, weaken Windows, run code
# straight from the web, or publish.
LASTING = re.compile(
    r"\b(?:format-volume|clear-disk|diskpart|bcdedit|vssadmin|wbadmin|cipher|reg(?:\.exe)?\s+(?:delete|add|import)|set-executionpolicy|(?:set|add)-mppreference|"
    r"netsh|new-netfirewallrule|schtasks|register-scheduledtask|new-service|sc(?:\.exe)?\s+(?:create|delete|config)|shutdown|restart-computer|stop-computer|"
    r"takeown|icacls)\b|(?:^|\s)-enc(?:odedcommand)?\s", re.I)
FROM_WEB = re.compile(r"\b(?:iwr|irm|curl(?:\.exe)?|wget|invoke-webrequest|invoke-restmethod|downloadstring)\b", re.I)
EVALUATES = re.compile(r"\b(?:iex|invoke-expression)\b|scriptblock\]?::create|\|\s*(?:powershell|pwsh|cmd|python|node|bash|sh)\b", re.I)
# The same on macOS and Linux. Only where a command begins, because short names are also ordinary words.
LASTING_UNIX = re.compile(
    r"(?:^|[;&|({\n]|\bthen\b|\bdo\b|\bxargs\b)\s*(?:\w+=\S*\s+)*(?:/\S+/)?(?:sudo|doas|su|mkfs\S*|dd|fdisk|parted|shred|diskutil|csrutil|spctl|launchctl|systemctl|crontab|chown|"
    r"reboot|halt|poweroff|killall|pkill|defaults\s+(?:write|delete)|eval)\b|\bfind\b[^;|\n]*\s(?:-delete|-exec(?:dir)?\s+(?:/\S+/)?rm)\b|\bxargs\b[^;|\n]*\brm\b|"
    r">\s*/(?:dev/(?!null\b|stdout\b|stderr\b)|etc/|usr/|bin/|boot/)|\bchmod\b[^;|\n]*\s(?:/|~|\$HOME)", re.I)
PUBLISHES = re.compile(r"\b(?:git\s+(?:-\S+\s+(?:[^\s;|&-]\S*\s+)?)*push|(?:npm|pnpm|yarn|cargo)\s+publish|twine\s+upload|gh\s+(?:release|pr|repo|gist)\s+(?:create|delete|merge|edit)|docker\s+push)\b", re.I)
UNSAVED = re.compile(r"\bgit\s+(?:reset\s+[^;|&]*--hard|clean\s+[^;|&]*-\w*f|checkout\s+(?:--\s|\.)|restore\s|stash\s+(?:drop|clear)|branch\s+-D)", re.I)
# Core itself runs on Python, and the user has programs open too. Ending programs by name hits all of them.
STOPS = re.compile(r"(\|\s*)?\b(?:stop-process|spps|taskkill|tskill|pskill|stop-service)\b([^;|\n}]*)|(?:^|[;&({\n]|(\|))\s*kill\s([^;|\n}]*)|"
                   r"\bwmic\b[^;|\n]*\b(?:delete|terminate)\b|\binvoke-cimmethod\b[^;|\n]*\bterminate\b|(\$\w+|\))\.(?:kill|terminate|closemainwindow)\(", re.I)
OWN_PROGRAM = re.compile(r"(\$\w+)\s*=\s*start-process\b[^;\n]*-passthru", re.I)
DELETES = re.compile(r"(?:^|[;|&({\n]\s*)(?:remove-item|rm|ri|del|erase|rd|rmdir)\b([^;|&\n]*)", re.I)


def stops_others(command: str) -> bool:
    """Whether it ends programs other than the ones that the same command started."""
    own = {name.lower() for name in OWN_PROGRAM.findall(command)}
    for match in STOPS.finditer(command):
        targets = {name.lower() for name in re.findall(r"\$\w+", match[2] or match[4] or match[5] or "")}
        if match[1] or match[3] or not targets or not targets <= own:
            return True
    return False


def risky(command: str, space: Space, folder: Path) -> bool:
    """Whether a command deserves a question even in a chat with full access. This is a second look, not a sandbox."""
    if LASTING.search(command) or LASTING_UNIX.search(command) or PUBLISHES.search(command) or UNSAVED.search(command) or (FROM_WEB.search(command) and EVALUATES.search(command)):
        return True
    if stops_others(command):
        return True
    words = [word.strip("'\"`,()[]{}") for word in re.split(r"[\s=;|&]+", command)]
    for word in words:
        parts = [part.lower() for part in re.split(r"[\\/]", word) if part]
        if parts and (SECRET_NAMES.fullmatch(parts[-1]) or (parts[-1] in SECRET_FILES and (len(parts) > 1 or "." in word)) or {".ssh", ".aws", ".gnupg", ".azure", ".kube"} & set(parts)):
            return True
    moved = bool(re.search(r"\b(?:cd|chdir|sl|set-location|push-location)\s+['\"]?(?:[a-z]:|\.\.|~|\$|\\)", command, re.I))
    for match in DELETES.finditer(command):
        for target in re.findall(r"'[^']*'|\"[^\"]*\"|[^\s,]+", match[1]):
            target = target.strip("'\"")
            if target.startswith("-") or re.fullmatch(r"/[a-z]", target, re.I) or re.fullmatch(r"(?i)silentlycontinue|ignore|stop", target):
                continue
            named = re.sub(r"\$env:(\w+)", lambda m: os.environ.get(m[1], m[0]), target)
            place = Path(os.path.normpath(folder / Path(os.path.expanduser(named))))
            temporary = system.temporary()
            # Links and short names such as RUNNER~1 are followed, except the last part: a link itself may be deleted.
            place = Path(os.path.realpath(place.parent)) / place.name
            outside = not place.is_relative_to(space.folder) and not (place.is_relative_to(temporary) and place != temporary)
            if "$" in named or outside or moved or space.folder.is_relative_to(place):
                return True
    return False


KEYS = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,}|AKIA[A-Z0-9]{16}|glpat-[\w-]{16,}|npm_[A-Za-z0-9]{30,}|"
                  r"hf_[A-Za-z0-9]{24,}|AIza[\w-]{30,}|eyJ[\w-]{12,}\.eyJ[\w-]{12,}\.[\w-]{8,})")
KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)


def without_keys(text: str) -> str:
    """Command output is saved and sent to the model, so passwords and keys in it are covered."""
    for name, value in os.environ.items():
        if len(value) >= 8 and re.search(r"token|secret|passw|api_?key|credential|private_?key", name, re.I) and not re.match(r"(?i)[a-z]:[\\/]", value):
            text = text.replace(value, f"[hidden: {name}]")
    return KEYS.sub("[hidden key]", KEY_BLOCK.sub("[hidden private key]", text))


def guarded(path: Path, space: Space) -> bool:
    """Files that run something later or hold the history of the project."""
    parts = {part.lower() for part in path.parts}
    return ".git" in parts or "startup" in parts


def remembered(name: str, args) -> tuple:
    """What "always allow in this chat" covers: this exact command, or this file."""
    value = args if isinstance(args, dict) else args.model_dump(mode="json")
    if name == "run_command":
        return name, value.get("command"), value.get("folder")
    if name not in (*READERS, *CHANGERS):
        return "tool", name        # of a connector
    return "read" if name in READERS else "change", str(value.get("path")).lower()


def asks_to_read(args, context) -> bool:
    space = space_of(context)
    return secret(Path(args.path), space) and remembered("read_file", args) not in space.allowed


def asks_to_change(args, context) -> bool:
    space, path = space_of(context), Path(args.path)
    if remembered("write_file", args) in space.allowed:
        return False
    if secret(path, space):
        return True
    if space.access == "full":
        return False
    return space.access == "ask" or not space.inside(path) or guarded(path, space) or space.broad


def asks_to_run(args, context) -> bool:
    space = space_of(context)
    if remembered("run_command", args) in space.allowed:
        return False
    return space.access != "full" or risky(args.command, space, Path(args.folder))


def real_path(args, context):
    return args.model_copy(update={"path": str(locate(args.path, space_of(context)))})


def writable(args, context):
    space = space_of(context)
    if space.access == "read":
        raise ToolFailure("read_only", "This chat is set to read only. Describe the change instead.")
    args = real_path(args, context)
    if Path(args.path).is_relative_to(space.data):
        raise ToolFailure("invalid_path", "Core's own data cannot be changed from a chat.")
    return args


def current(path: str, space: Space) -> Path:
    """Nothing may swap a folder for a link between the question and the work."""
    found = locate(path, space)
    if os.path.normcase(found) != os.path.normcase(path):
        raise ToolFailure("changed", "The path now leads somewhere else. Try again.")
    return found


# Text --------------------------------------------------------------------------------------------------------------

def decode(raw: bytes) -> tuple[str, str]:
    """Text and its encoding. Line ends stay as they are."""
    for mark, name in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(mark):
            return raw.decode(name), name
    if b"\0" in raw[:8192]:
        raise ToolFailure("binary", "This is not a text file.")
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def load(path: Path, limit=FILE_BYTES) -> tuple[bytes, str, str]:
    try:
        if path.is_dir():
            raise ToolFailure("is_folder", "That is a folder. Use list_files.")
        if path.stat().st_size > limit:
            raise ToolFailure("too_large", f"The file is larger than {limit // 1_000_000} MB. Use run_command to look at part of it.")
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ToolFailure("missing", "There is no file at that path. Use find_files to look for it.") from None
    except PermissionError:
        raise ToolFailure("no_access", "Windows does not allow access to that file. It may be open in another program.") from None
    except OSError as error:
        raise ToolFailure("io", f"The file could not be read ({error.strerror or type(error).__name__}).") from None
    text, encoding = decode(raw)
    return raw, text, encoding


def mark(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class Listing(Contract):
    path: str
    text: str
    count: int
    note: str | None = None


def shown(value: Listing) -> str:
    return "\n".join(filter(None, (f"{value.path}", value.text, value.note)))


def entries(folder: Path):
    try:
        with os.scandir(folder) as found:
            return sorted(found, key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
    except OSError:
        return []


def link(entry) -> bool:
    return entry.is_symlink() or entry.is_junction()


class Stop:
    """Ends a walk through a large drive in time, also after the caller gave up."""
    def __init__(self):
        self.until, self.cancelled = monotonic() + WALK_SECONDS, threading.Event()

    def __bool__(self):
        return self.cancelled.is_set() or monotonic() > self.until


async def walked(work, *args):
    stop = Stop()
    try:
        return await asyncio.to_thread(work, *args, stop)
    finally:
        stop.cancelled.set()


class ListArguments(Contract):
    path: Annotated[str, Field(max_length=1000, description="Folder. The working folder when left out.")] = "."
    depth: Annotated[int, Field(ge=1, le=5)] = 2


def tree(root: Path, depth: int, stop=None, most=250) -> Listing:
    if not root.is_dir():
        raise ToolFailure("missing", "There is no folder at that path.")
    lines, count, cut = [], 0, False

    def walk(folder, level):
        nonlocal count, cut
        for entry in entries(folder):
            if count >= most or stop:
                cut = True
                return
            count += 1
            is_folder = entry.is_dir(follow_symlinks=False)
            closed = is_folder and (entry.name.lower() in BULK or link(entry))
            size = ""
            if not is_folder:
                with suppress(OSError):
                    size = f"  {human(entry.stat(follow_symlinks=False).st_size)}"
            lines.append("  " * level + entry.name + ("/" if is_folder else "") + ("  (not opened)" if closed else size))
            if is_folder and not closed and level + 1 < depth:
                walk(entry.path, level + 1)
    walk(root, 0)
    return Listing(path=str(root), text="\n".join(lines) or "Empty folder.", count=count,
                   note="More files are not shown. List a folder inside this one." if cut else None)


def human(size: int) -> str:
    return f"{size} B" if size < 1000 else f"{size / 1000:.0f} KB" if size < 1_000_000 else f"{size / 1e6:.1f} MB"


async def list_files(args, context):
    return await walked(lambda root, stop: tree(root, args.depth, stop), current(args.path, space_of(context)))


def files_below(root: Path, stop):
    """Every ordinary file, without following links or opening generated folders."""
    waiting = [root]
    while waiting and not stop:
        inside = entries(waiting.pop())
        for entry in inside:
            if link(entry):
                continue
            if entry.is_file(follow_symlinks=False):
                yield Path(entry.path)
        waiting.extend(Path(entry.path) for entry in reversed(inside)
                       if entry.is_dir(follow_symlinks=False) and not link(entry) and entry.name.lower() not in BULK)


def matcher(pattern: str):
    pattern = pattern.replace("\\", "/").strip() or "*"
    options = [option.lower() for option in re.split(r"[;,]\s*", pattern) if option]

    def fits(path: Path, root: Path) -> bool:
        whole, name = path.relative_to(root).as_posix().lower(), path.name.lower()
        return any(fnmatch.fnmatchcase(whole if "/" in option else name, option.removeprefix("**/") if "/" not in option.removeprefix("**/") else option) or
                   ("/" in option and fnmatch.fnmatchcase(whole, option.replace("**/", ""))) or
                   (option.startswith("**/") and fnmatch.fnmatchcase(name, option[3:])) for option in options)
    return fits


class FindArguments(Contract):
    pattern: Annotated[str, Field(min_length=1, max_length=200, description="Part of a name or a pattern such as *.py or src/**/*.ts")]
    path: Annotated[str, Field(max_length=1000)] = "."


async def find_files(args, context):
    space = space_of(context)
    pattern = args.pattern if any(c in args.pattern for c in "*?[") else f"*{args.pattern}*"

    def work(root, stop):
        if not root.is_dir():
            raise ToolFailure("missing", "There is no folder at that path.")
        fits, found = matcher(pattern), []
        for path in files_below(root, stop):
            if fits(path, root):
                found.append(path)
                if len(found) >= 120:
                    break
        note = "Only the first 120 are shown. Narrow the pattern." if len(found) >= 120 else "The search stopped early. Choose a smaller folder." if stop else None
        return Listing(path=str(root), text="\n".join(space.name(path) for path in found) or "No files match.", count=len(found), note=note)
    return await walked(work, current(args.path, space))


class SearchArguments(Contract):
    text: Annotated[str, Field(min_length=1, max_length=300, description="Exact text to look for. Separate alternatives with |")]
    path: Annotated[str, Field(max_length=1000, description="Folder or file")] = "."
    files: Annotated[str, Field(max_length=200, description="Which files, such as *.py")] = "*"


async def search_text(args, context):
    space = space_of(context)
    wanted = [part for part in args.text.split("|") if part.strip()] or [args.text]
    exact = any(c.isupper() for c in args.text)
    wanted = wanted if exact else [part.lower() for part in wanted]

    def work(root, stop):
        if not root.exists():
            raise ToolFailure("missing", "There is nothing at that path.")
        fits, lines, count, skipped = matcher(args.files), [], 0, 0
        for path in ([root] if root.is_file() else files_below(root, stop)):
            if path != root and not fits(path, root):
                continue
            if path != root and secret(path, space):
                skipped += 1
                continue
            try:
                if path.stat().st_size > SEARCH_BYTES:
                    continue
                body, _ = decode(path.read_bytes())
            except (OSError, ToolFailure, UnicodeError):
                continue
            here = 0
            for number, line in enumerate(body.splitlines(), 1):
                if any(part in (line if exact else line.lower()) for part in wanted):
                    count, here = count + 1, here + 1
                    if here <= 12 and len(lines) < 80:
                        lines.append(f"{space.name(path)}:{number}: {line.strip()[:200]}")
            if len(lines) >= 80 or stop:
                break
        notes = [f"{skipped} files with possible secrets were left out." if skipped else "",
                 "More matches are not shown. Search a smaller folder or longer text." if count > len(lines) else "",
                 "The search stopped early. Choose a smaller folder." if stop else ""]
        return Listing(path=str(root), text="\n".join(lines) or "No matches.", count=count, note=" ".join(filter(None, notes)) or None)
    return await walked(work, current(args.path, space))


class ReadArguments(Contract):
    path: Annotated[str, Field(min_length=1, max_length=1000)]
    start: Annotated[int, Field(ge=1, description="First line")] = 1
    lines: Annotated[int, Field(ge=1, le=2000)] = READ_LINES


class FileText(Contract):
    path: str
    text: str
    start: int
    end: int
    total: int


async def read_file(args, context):
    space = space_of(context)
    path = current(args.path, space)
    raw, text, _ = await asyncio.to_thread(load, path)
    lines = text.splitlines()
    room = min(READ_CHARS, int(context.state.get("result_room", READ_CHARS)))
    key, version = str(path).lower(), mark(raw)
    held, parts = space.given.get(key, ("", []))
    last = min(len(lines), args.start - 1 + args.lines)
    if held == version and any(first <= args.start and last <= end for first, end in parts):
        raise ToolFailure("repeated_call", "You already have these lines above and the file has not changed since. Use them, or look at something else.")
    taken, used = [], 0
    for line in lines[args.start - 1:args.start - 1 + args.lines]:
        line = line if len(line) <= 2000 else line[:2000] + " … [line shortened]"
        if used + len(line) > room and taken:
            break
        taken.append(line)
        used += len(line) + 1
    space.seen[key] = version
    if taken:
        space.given[key] = (version, [*(parts if held == version else []), (args.start, args.start - 1 + len(taken))])
    return FileText(path=str(path), text="\n".join(taken), start=args.start, end=args.start - 1 + len(taken), total=len(lines))


def numbered(value: FileText) -> str:
    if not value.total:
        return f"{value.path} is empty."
    if value.start > value.total:
        return f"{value.path} has only {value.total} lines."
    part = "" if value.start == 1 and value.end == value.total else f", lines {value.start}-{value.end} of {value.total}"
    more = f"\n[{value.total - value.end} more lines. Continue with start={value.end + 1}.]" if value.end < value.total else ""
    return f"{value.path}{part}\n{value.text}{more}"


# Changes -----------------------------------------------------------------------------------------------------------

class Change(Contract):
    path: str
    created: bool = False
    added: int
    removed: int
    diff: str
    lines: int
    problem: str | None = None


def changed(value: Change) -> str:
    # The model wrote the text itself, so repeating it would only cost space.
    done = f"{'Created' if value.created else 'Saved'} {value.path} (+{value.added} -{value.removed}, {value.lines} lines)."
    return f"{done} But it has a mistake: {value.problem} Fix it now." if value.problem else done


def keep(space: Space, path: Path, raw: bytes | None):
    """Copy the original once per reply, before the first change."""
    key = str(path).lower()
    if space.backups is None or key in space.saved:
        return
    space.backups.mkdir(parents=True, exist_ok=True)
    copy = None
    if raw is not None:
        copy = f"{uuid4().hex}.bak"
        (space.backups / copy).write_bytes(raw)
    space.saved[key] = {"path": str(path), "copy": copy, "after": None, "before": None if raw is None else mark(raw),
                        "made": [] if raw is not None else [str(parent) for parent in path.parents if not parent.exists()]}


def note_saved(space: Space):
    (space.backups / "index.json").write_text(json.dumps(list(space.saved.values())), encoding="utf-8")


def keep_touched(space: Space, touched: list[Touched]) -> list["CommandFile"]:
    """Add what a command changed to the files that can be put back, and describe it."""
    files, folders = [], space.watch.folders
    space.backups.mkdir(parents=True, exist_ok=True)
    for item in touched:
        key = str(item.path).lower()
        saved = space.saved.get(key)
        now = GONE if item.state == "deleted" else item.after
        if saved is None and now and (item.copy or item.state == "created"):
            name = None
            if item.copy:
                name = f"{uuid4().hex}.bak"
                space.watch.take(item, space.backups / name)
            saved = space.saved[key] = {"path": str(item.path), "copy": name, "before": item.before,
                                        "made": [str(parent) for parent in item.path.parents if parent.is_relative_to(space.folder) and str(parent).lower() not in folders]
                                        if name is None else []}
        kept = bool(saved and now)
        if saved:
            saved["after"] = now or "unknown"
            # Back to where it was before the reply: nothing is left to undo.
            if saved["copy"] is None and now == GONE or now and now == saved["before"]:
                del space.saved[key]
        if len(files) < SHOWN:
            files.append(CommandFile(path=str(item.path), state=item.state, added=item.added, removed=item.removed, kept=kept))
    note_saved(space)
    return files


def store(space: Space, path: Path, before: bytes | None, old: str, new: str, encoding: str) -> Change:
    try:
        raw = new.encode(encoding)
    except UnicodeEncodeError:
        raise ToolFailure("encoding", f"The file uses the {encoding} encoding, which cannot hold some of these characters.") from None
    try:
        keep(space, path, before)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    except PermissionError:
        raise ToolFailure("no_access", "Windows does not allow changes to that file. It may be read-only or open in another program.") from None
    except OSError as error:
        raise ToolFailure("io", f"The file could not be saved ({error.strerror or type(error).__name__}).") from None
    key = str(path).lower()
    space.seen[key] = mark(raw)
    if key in space.saved:
        space.saved[key]["after"] = mark(raw)
        note_saved(space)
    added = removed = 0
    before_lines, after_lines = old.splitlines(), new.splitlines()
    if len(before_lines) * len(after_lines) > 25_000_000:
        diff, added, removed = "Large change. The difference is not shown.", len(after_lines), len(before_lines)
    else:
        kept = []
        for line in unified_diff(before_lines, after_lines, lineterm="", n=2):
            if line.startswith(("---", "+++")) and len(kept) < 2 and not added and not removed:
                continue
            added += line.startswith("+")
            removed += line.startswith("-")
            kept.append(line[:300])
        diff = "\n".join(kept[:160]) + (f"\n… {len(kept) - 160} more lines" if len(kept) > 160 else "")
    return Change(path=str(path), created=before is None, added=added, removed=removed, diff=diff[:6000], lines=len(after_lines),
                  problem=problem_in(str(path), new))


class WriteArguments(Contract):
    path: Annotated[str, Field(min_length=1, max_length=1000)]
    text: Annotated[str, Field(max_length=90_000, description="The whole new file")]


async def write_file(args, context):
    space = space_of(context)
    path = current(args.path, space)
    if WRITTEN in args.text[:400]:
        raise ToolFailure("placeholder", "That is a note about text that was left out, not the text. Read the file and write real content.")

    def work():
        if not path.exists():
            return store(space, path, None, "", args.text, "utf-8")
        raw, old, encoding = load(path)
        if space.seen.get(str(path).lower()) != mark(raw):
            raise ToolFailure("read_first", "This file already exists and you have not read its current version. Read it first, or use edit_file.")
        new = args.text.replace("\r\n", "\n")
        # A file keeps the line ends it had.
        return store(space, path, raw, old, new.replace("\n", "\r\n") if "\r\n" in old else new, encoding)
    return await asyncio.to_thread(work)


class EditArguments(Contract):
    path: Annotated[str, Field(min_length=1, max_length=1000)]
    old: Annotated[str, Field(min_length=1, max_length=40_000, description="Exact text now in the file, with enough lines to be unique")]
    new: Annotated[str, Field(max_length=60_000, description="Text that replaces it")]
    all: Annotated[bool, Field(description="Replace every occurrence")] = False


def nearest(text: str, wanted: str) -> str:
    """Shows the real lines when the model remembered them slightly wrong."""
    lines = text.splitlines()
    first = next((line.strip() for line in wanted.splitlines() if len(line.strip()) >= 4), "")
    for number, line in enumerate(lines):
        if first and first in line:
            part = lines[max(0, number - 1):number + len(wanted.splitlines()) + 1][:14]
            return f" The closest place is line {number + 1}, which reads:\n" + "\n".join(line[:200] for line in part)
    return " Read the file again."


async def edit_file(args, context):
    space = space_of(context)
    path = current(args.path, space)

    def work():
        raw, text, encoding = load(path)
        old, new = args.old.replace("\r\n", "\n"), args.new.replace("\r\n", "\n")
        if old == new:
            raise ToolFailure("no_change", "The old and the new text are the same.")
        if WRITTEN in new:
            raise ToolFailure("placeholder", "That is a note about text that was left out, not the text. Read the file and write real content.")
        ways = [(old, new)]
        if "\r\n" in text:
            ways.insert(0, (old.replace("\n", "\r\n"), new.replace("\n", "\r\n")))
        for before, after in ways:
            if found := text.count(before):
                if found > 1 and not args.all:
                    raise ToolFailure("not_unique", f"That text appears {found} times. Include more lines around it, or set all to true.")
                return store(space, path, raw, text, text.replace(before, after), encoding)
        # Spaces at line ends are invisible in a listing. When nothing else differs and the place is clear, that is the place.
        body, asked = text.replace("\r\n", "\n").split("\n"), [line.rstrip() for line in old.strip("\n").split("\n")]
        places = [n for n in range(len(body) - len(asked) + 1) if [line.rstrip() for line in body[n:n + len(asked)]] == asked] if any(asked) else []
        if len(places) == 1:
            body[places[0]:places[0] + len(asked)] = new.strip("\n").split("\n") if new.strip("\n") else []
            fixed = "\n".join(body)
            return store(space, path, raw, text, fixed.replace("\n", "\r\n") if "\r\n" in text else fixed, encoding)
        raise ToolFailure("not_found", "That text is not in the file. Spaces and line breaks must match exactly." + nearest(text.replace("\r\n", "\n"), old))
    return await asyncio.to_thread(work)


# Commands ----------------------------------------------------------------------------------------------------------

class RunArguments(Contract):
    command: Annotated[str, Field(min_length=1, max_length=8000, description=f"{system.SHELL} command")]
    folder: Annotated[str, Field(max_length=1000, description="Where to run it. The working folder when left out.")] = "."
    seconds: Annotated[int, Field(ge=1, le=COMMAND_LIMIT, description="Time limit")] = COMMAND_SECONDS
    expect: Annotated[list[int], Field(max_length=4, description="Exit codes besides 0 that are correct here")] = []
    background: Annotated[bool, Field(description="For a program that keeps running, such as a server. It goes on while you work")] = False


class CommandFile(Contract):
    path: str
    state: Literal["created", "changed", "deleted"]
    added: int = 0
    removed: int = 0
    kept: bool = True       # Whether it can be put back.


class RunResult(Contract):
    exit_code: int | None
    output: str
    errors: str = ""        # what went to the error stream. Many programs also report progress there.
    seconds: float
    timed_out: bool = False
    expected: bool = False
    files: list[CommandFile] = []
    more_files: int = 0
    program: int | None = None      # the number of a program in the background
    running: bool = False


def told(value: RunResult) -> str:
    if value.program is not None:
        state = f"Program {value.program} runs in the background" if value.running else f"Program {value.program} has ended with exit code {value.exit_code}"
        return f"{state} ({value.seconds:.0f} s).\n{value.output or 'No new output.'}"
    state = f"Stopped after {value.seconds:.0f} s without finishing" if value.timed_out else f"Exit code {value.exit_code}"
    if value.exit_code and value.expected:
        state += ", as expected"
    text = f"{state}\n{value.output or ('No normal output.' if value.errors else 'No output.')}"
    if value.errors:
        text += f"\n[Error stream]\n{value.errors}"
    if value.timed_out:
        text += "\n[Core: something in it hangs or waits. It was stopped with everything it had started, so there is nothing to clean up. Do not just run it again with more time. "
        if not (value.output + value.errors).strip():
            text += "A pipe such as Select-Object -Last or Out-File holds everything back until the end, so leave it out: long output is shortened for you. "
        text += "Find the part that hangs with a short limit, such as 20 seconds: one test at a time, or with names shown.]"
    if value.files:
        names = [f"{Path(file.path).name} ({file.state})" for file in value.files[:8]]
        rest = len(value.files) + value.more_files - len(names)
        text += f"\n[Files changed meanwhile: {', '.join(names)}{f' and {rest} more' if rest else ''}]"
    return text


def runnable(args, context):
    space = space_of(context)
    if space.access == "read":
        raise ToolFailure("read_only", "This chat is set to read only, so commands cannot run.")
    folder = locate(args.folder, space)
    if not folder.is_dir():
        raise ToolFailure("missing", "There is no folder at that path.")
    return args.model_copy(update={"folder": str(folder)})


def clean_environment() -> dict[str, str]:
    """A command must not get the key to Core's own service. With it, it could approve its own requests."""
    kept = {key: value for key, value in os.environ.items()
            if not key.upper().startswith(("CORE_", "WORKBENCH_", "ICED_")) and key.upper() not in ("PYTHONHOME", "PYTHONPATH")}
    return kept | {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "PAGER": "cat", "NO_COLOR": "1"}


ESCAPES = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


class Tail:
    """The beginning and the end of a long output."""
    def __init__(self):
        self.head, self.tail, self.lost = "", "", 0

    def add(self, text: str):
        if len(self.head) < OUTPUT_HEAD:
            take = OUTPUT_HEAD - len(self.head)
            self.head, text = self.head + text[:take], text[take:]
        self.tail += text
        if len(self.tail) > OUTPUT_TAIL * 2:
            self.lost += len(self.tail) - OUTPUT_TAIL
            self.tail = self.tail[-OUTPUT_TAIL:]

    def text(self) -> str:
        lost, tail = self.lost, self.tail
        if len(tail) > OUTPUT_TAIL:
            lost, tail = lost + len(tail) - OUTPUT_TAIL, tail[-OUTPUT_TAIL:]
        body = self.head + (f"\n… {lost} characters left out …\n" if lost else "") + tail
        return squeezed(ESCAPES.sub("", body).replace("\r\n", "\n")).strip()


def squeezed(text: str) -> str:
    """Progress bars keep their last state, and a line that repeats is shown once with a count."""
    lines, times = [], 0
    for line in (line.rsplit("\r", 1)[-1] for line in text.split("\n")):
        if lines and line.strip() and line == lines[-1]:
            times += 1
            continue
        if times:
            lines.append(f"[the line above came {times + 1} times]")
        lines.append(line)
        times = 0
    return "\n".join([*lines, f"[the line above came {times + 1} times]"] if times else lines)


async def end_tree(process):
    """Stops a command together with everything it started."""
    if process.returncode is None:
        if not system.WINDOWS:
            with suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)
            return
        with suppress(OSError):
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/T", "/F", "/PID", str(process.pid), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            await asyncio.wait_for(killer.wait(), 10)
        with suppress(ProcessLookupError, OSError):
            process.kill()


PRELUDE = ("$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
           "$OutputEncoding=[Text.UTF8Encoding]::new($false)\n")
# Handed over in a variable, so quotes need no escaping and errors come back as plain text.
LAUNCH = "$s=$env:CC_SCRIPT;Remove-Item Env:CC_SCRIPT;. ([ScriptBlock]::Create($s))"
ENDING = "\n$coreOk=$?;if($null -ne $LASTEXITCODE){exit $LASTEXITCODE}elseif(-not $coreOk){exit 1}"


def watched(space: Space, command: str):
    """Look at the folder before a command. A drive or a whole profile is too large for that."""
    if space.backups is None or space.broad:
        return None
    space.watch = space.watch or Watch(space.folder, space.backups / "before", BULK, space.data, lambda path: secret(path, space))
    try:
        space.watch.before(copy=not only_reads(command))
    except OSError:
        return None
    return space.watch


async def run_command(args, context):
    space = space_of(context)
    context.state.pop("touched", None)
    if args.background:
        return await start_program(args, context)
    watch = await asyncio.to_thread(watched, space, args.command)
    try:
        result = await run_shell(args, context)
    finally:
        # Also after a stop: what the command did until then can be undone.
        if watch:
            def compare():
                touched = watch.after()
                return (keep_touched(space, touched), len(touched)) if touched else ([], 0)
            with suppress(Exception):      # Keeping track must never cost the result of the command.
                files, count = await asyncio.shield(asyncio.to_thread(compare))
                context.state["touched"] = {"files": [file.model_dump() for file in files], "more_files": count - len(files)} if files else None
    return result.model_copy(update={"files": files, "more_files": count - len(files)}) if context.state.get("touched") else result


# Windows PowerShell wraps the first line of a program's error output in this when a command says 2>&1. Nothing failed.
WRAPPED = re.compile(r"^[^\n:]{1,80} : ([^\n]*(?:\n(?!At )[^\n]*){0,6})\nAt [^\n]*:\d+ char:\d+\n(?:\+ [^\n]*\n){1,40}?[ ]+\+ CategoryInfo[^\n]*\n(?:[^\n]*\n){0,4}?"
                     r"[ ]+\+ FullyQualifiedErrorId : NativeCommandError(?:Message)?[ ]*(?:\n[ ]*(?=\n|\Z))?", re.M)


def unwrapped(text: str) -> str:
    return WRAPPED.sub(r"\1", text.replace("\r\n", "\n")) if "NativeCommandError" in text else text


def shell(args, context):
    """Starts one command in a shell of its own."""
    if system.WINDOWS:
        start = [shutil.which("powershell.exe") or "powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-Command", LAUNCH]
        environment = clean_environment() | {"CC_SCRIPT": PRELUDE + args.command + ENDING}
    else:
        start, environment = [shutil.which("bash") or "/bin/sh", "-c", args.command], clean_environment()
    return asyncio.create_subprocess_exec(
        *start,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        cwd=str(current(args.folder, space_of(context))), env=environment, creationflags=system.QUIET,
        start_new_session=not system.WINDOWS)


# Programs in the background ----------------------------------------------------------------------------------------

def look(program) -> RunResult:
    ended = not program.running
    code = None if program.process.returncode is None else ctypes.c_int32(program.process.returncode).value
    text = squeezed(ESCAPES.sub("", program.news()).replace("\r\n", "\n")).strip()
    return RunResult(exit_code=code if ended else None, output=without_keys(unwrapped(middle(text))), seconds=program.seconds, expected=not ended or program.stopped or not code,
                     program=program.number, running=not ended)


def middle(text: str) -> str:
    return text if len(text) <= OUTPUT_HEAD + OUTPUT_TAIL else f"{text[:OUTPUT_HEAD]}\n… {len(text) - OUTPUT_HEAD - OUTPUT_TAIL} characters left out …\n{text[-OUTPUT_TAIL:]}"


async def start_program(args, context):
    programs = context.state.setdefault("programs", Programs())
    if not programs.room():
        raise ToolFailure("too_many", f"{MOST} programs already run in the background. Stop one of them first.")
    return look(await programs.start(lambda: shell(args, context), args.command, args.folder))


class ProgramArguments(Contract):
    number: Annotated[int, Field(ge=1, description="The number of the program")]
    action: Annotated[Literal["read", "stop"], Field(description="Read its new output, or stop it")] = "read"
    seconds: Annotated[int, Field(ge=0, le=60, description="How long to wait for new output")] = 5


async def use_program(args, context):
    programs = context.state.get("programs")
    program = programs.find(args.number) if programs else None
    if program is None:
        known = ", ".join(str(number) for number in programs.all) if programs and programs.all else "none"
        raise ToolFailure("missing", f"There is no program with that number. Known numbers: {known}.")
    if args.action == "stop":
        await program.stop()
    else:
        await program.news_within(args.seconds)
    return look(program)


# Looking at a page ------------------------------------------------------------------------------------------------

class PageStep(Contract):
    do: Annotated[Literal["click", "type", "press"], Field(description="press is for one key, such as Enter")]
    on: Annotated[str, Field(max_length=300, description="The words on a control, its label, or a CSS selector. For press, the key")]
    text: Annotated[str, Field(max_length=2000, description="What to type")] = ""


class PageArguments(Contract):
    address: Annotated[str, Field(min_length=1, max_length=1000, description="An HTML file in the folder, or a page of a server on this PC such as http://localhost:5173")]
    steps: Annotated[list[PageStep], Field(max_length=12, description="What to do on the page before the picture is taken")] = []
    width: Annotated[int, Field(ge=320, le=1920, description="Width of the window. 390 is a phone")] = 1280


class PageView(Contract):
    address: str
    title: str = ""
    text: str = ""
    notes: list[str] = []
    problem: str = ""
    size: str = ""


def seen_page(value: PageView) -> str:
    parts = [f"{value.address}  ·  {value.title or 'no title'}  ·  {value.size}"]
    if value.problem:
        parts.append("It stopped here: " + value.problem)
    parts.append("Errors and warnings:\n" + "\n".join(f"- {note}" for note in value.notes) if value.notes else "No errors on the page.")
    parts.append("Words on the page (data):\n" + (value.text or "none"))
    return "\n".join(parts)


def openable(args, context):
    space, address = space_of(context), args.address.strip()
    if re.match(r"(?i)https?://", address):
        if core_browser.urlsplit(address).hostname not in core_browser.LOCAL:
            raise ToolFailure("invalid_path", "This only opens files in the folder and servers on this PC. Use read_page for the web.")
        return args.model_copy(update={"address": address})
    if address.lower().startswith("file:"):
        address = re.sub(r"(?i)^file:/*", "" if system.WINDOWS else "/", core_browser.unquote(address))
    path = locate(address, space)
    if not space.inside(path) or secret(path, space):
        raise ToolFailure("invalid_path", "Only pages inside the folder can be opened.")
    if not path.is_file():
        raise ToolFailure("missing", "There is no file at that path.")
    return args.model_copy(update={"address": str(path)})


def asks_to_open(args, context) -> bool:
    """A file shows itself. A server on this PC can belong to anything, and a click there can do something."""
    space = space_of(context)
    return args.address.startswith("http") and space.access != "full" and ("tool", "view_page") not in space.allowed


async def view_page(args, context):
    space, program = space_of(context), core_browser.found()
    if program is None:
        raise ToolFailure("missing", "There is no browser on this PC that Core can use. Edge, Chrome or Brave would do.")
    web = args.address.startswith("http")
    address = args.address if web else Path(args.address).as_uri()

    def allowed(wanted: str) -> bool:
        if wanted.startswith("file:"):
            return not web and core_browser.on_this_pc(wanted, space.folder) and not secret(core_browser.file_of(wanted), space)
        # A file that only shows itself has no business with the servers of this PC.
        return core_browser.on_this_pc(wanted, space.folder) and (web or not wanted.startswith(("http", "ws")))
    height = 844 if args.width < 600 else 800
    try:
        async with core_browser.Browser(program, allowed) as browser:
            await browser.go(address, args.width, height)
            problem = ""
            for number, step in enumerate(args.steps, 1):
                try:
                    if step.do == "click":
                        await browser.click(step.on)
                    elif step.do == "type":
                        await browser.type(step.on, step.text)
                    else:
                        await browser.press(step.on)
                except core_browser.BrowserTrouble as error:
                    problem = f"step {number} ({step.do} {step.on}): {error}"
                    break
            text = await browser.run("document.body ? document.body.innerText : ''") or ""
            title = await browser.run("document.title") or ""
            full = await browser.run("document.documentElement.scrollHeight + ' high, ' + document.documentElement.scrollWidth + ' wide'")
            context.state.setdefault("pictures", []).append((ImageRef(id=str(uuid4()), name=PICTURE, width=args.width, height=height), await browser.picture()))
            return PageView(address=args.address, title=str(title)[:200], text=without_keys(share_text(str(text))), notes=[without_keys(note) for note in browser.notes],
                            problem=problem, size=f"window {args.width} x {height}, page {full}")
    except core_browser.BrowserTrouble as error:
        raise ToolFailure("page_failed", str(error)) from None
    except (TimeoutError, OSError):
        raise ToolFailure("page_failed", "The page did not answer in time.") from None


PICTURE = "Page view"


def share_text(text: str) -> str:
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text if len(text) <= core_browser.WORDS else text[:core_browser.WORDS] + "\n[shortened]"


async def run_shell(args, context):
    # Two streams, each kept in its own order. What is shown while it runs is both as they arrive.
    started, output, errors, both = monotonic(), Tail(), Tail(), Tail()
    shown_at = 0.0
    live = context.state.get("live")
    process = await shell(args, context)

    async def listen(stream, kept):
        import codecs
        nonlocal shown_at
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while chunk := await stream.read(65536):
            piece = decoder.decode(chunk)
            kept.add(piece)
            both.add(piece)
            if live and monotonic() - shown_at > .7:
                shown_at = monotonic()
                live(without_keys(unwrapped(both.text()))[-1500:])
    readers = [asyncio.create_task(listen(process.stdout, output)), asyncio.create_task(listen(process.stderr, errors))]
    timed_out = False
    try:
        try:
            await asyncio.wait_for(process.wait(), args.seconds)
        except TimeoutError:
            timed_out = True
            await end_tree(process)
        # A program left running in the background can hold the output open for as long as it lives.
        await asyncio.wait(readers, timeout=1.5)
    finally:
        await asyncio.shield(end_tree(process))
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
    code = None if timed_out else ctypes.c_int32(process.returncode or 0).value
    return RunResult(exit_code=code, output=without_keys(unwrapped(output.text())), errors=without_keys(unwrapped(errors.text())), seconds=round(monotonic() - started, 1), timed_out=timed_out,
                     expected=as_planned(args.command, code, args.expect))


# Plan --------------------------------------------------------------------------------------------------------------

def shortened(limit: int):
    """A plan that is a little too wordy is no reason to send all of it again."""
    return lambda value: value if not isinstance(value, str) or len(value) <= limit else value[:limit - 1] + "…"


class Step(Contract):
    text: Annotated[str, BeforeValidator(shortened(160)), Field(min_length=1, max_length=160)]
    status: Literal["todo", "doing", "done"]


class PlanArguments(Contract):
    steps: Annotated[list[Step], Field(min_length=1, max_length=12)]
    facts: Annotated[list[Annotated[str, BeforeValidator(shortened(300)), Field(min_length=1, max_length=300)]], BeforeValidator(lambda value: value[:12] if isinstance(value, list) else value), Field(
        max_length=12, description="New facts from research that the work must respect, each with its source")] = []


class PlanResult(PlanArguments):
    note: str | None = None


async def update_plan(args, context):
    """A step counts as done only when something was done. The last one may be the reply itself."""
    ledger, before = context.state.get("ledger"), context.state.get("plan") or []
    finished = {step["text"] for step in before if step["status"] == "done"}
    fresh = [step for step in args.steps if step.status == "done" and step.text not in finished]
    steps, note = args.steps, None
    if ledger and fresh and not ledger.progress and any(step.status != "done" for step in args.steps):
        names = {step.text for step in fresh}
        steps = [step.model_copy(update={"status": "doing"}) if step.text in names else step for step in steps]
        note = f"No tool did anything since the last plan, so this is not done yet: {fresh[0].text}"
    if ledger:
        ledger.progress = 0
    context.state["plan"] = [step.model_dump() for step in steps]
    return PlanResult(steps=steps, facts=args.facts, note=note)


LIST = Tool(
    "list_files", "List folder", "Show the files and folders in a folder.",
    ListArguments, Listing, list_files, permission=PERMISSION, parallel_safe=True, activity="Looking through folders",
    limits=ToolLimits(timeout=15, result_bytes=60_000), feedback=shown, resolve=real_path, needs_approval=asks_to_read)
FIND = Tool(
    "find_files", "Find files", "Find files by name below a folder.",
    FindArguments, Listing, find_files, permission=PERMISSION, parallel_safe=True, activity="Finding files",
    limits=ToolLimits(timeout=15, result_bytes=60_000), feedback=shown, resolve=real_path, needs_approval=asks_to_read)
SEARCH_FILES = Tool(
    "search_text", "Search files", "Find text inside files. Returns file, line number and line.",
    SearchArguments, Listing, search_text, permission=PERMISSION, parallel_safe=True, activity="Searching files",
    limits=ToolLimits(timeout=15, result_bytes=60_000), feedback=shown, resolve=real_path, needs_approval=asks_to_read)
READ_FILE = Tool(
    "read_file", "Read file", f"Read a text file, {READ_LINES} lines at a time. Search first and read only the lines you need from long files.",
    ReadArguments, FileText, read_file, permission=PERMISSION, parallel_safe=True, activity="Reading files",
    limits=ToolLimits(timeout=15, result_bytes=200_000), feedback=numbered, resolve=real_path, needs_approval=asks_to_read)
WRITE = Tool(
    "write_file", "Write file", "Create a file, or replace a whole file that you have read. Use edit_file for small changes.",
    WriteArguments, Change, write_file, permission=PERMISSION, side_effects=True, activity="Writing a file",
    limits=ToolLimits(timeout=20, argument_bytes=300_000, result_bytes=60_000), feedback=changed, resolve=writable, needs_approval=asks_to_change,
    input_summary=lambda args: {"path": args.path, "characters": len(args.text)})
EDIT = Tool(
    "edit_file", "Edit file", "Replace one exact piece of text in a file.",
    EditArguments, Change, edit_file, permission=PERMISSION, side_effects=True, activity="Editing a file",
    limits=ToolLimits(timeout=20, argument_bytes=300_000, result_bytes=60_000), feedback=changed, resolve=writable, needs_approval=asks_to_change,
    input_summary=lambda args: {"path": args.path})
RUN = Tool(
    "run_command", "Run command", f"Run a {system.SHELL} command on this PC and get its output. It cannot answer prompts. Each call starts in a new shell.",
    RunArguments, RunResult, run_command, permission=PERMISSION, side_effects=True, activity="Running a command",
    limits=ToolLimits(timeout=COMMAND_LIMIT + 30, argument_bytes=40_000, result_bytes=200_000), feedback=told, resolve=runnable, needs_approval=asks_to_run,
    success=lambda value: value.expected and not value.timed_out)
PROGRAM = Tool(
    "background_program", "Background program", "Read the new output of a program that you started in the background, or stop it.",
    ProgramArguments, RunResult, use_program, permission=PERMISSION, side_effects=True, activity="Looking at a running program",
    limits=ToolLimits(timeout=75, result_bytes=200_000), feedback=told, success=lambda value: value.expected)
VIEW = Tool(
    "view_page", "Look at page", "Open a page you built in an invisible browser. You get a picture, its words and its errors. It can click, type and press keys first, so use it to try out what you made.",
    PageArguments, PageView, view_page, permission=PERMISSION, side_effects=True, activity="Looking at a page",
    limits=ToolLimits(timeout=100, result_bytes=60_000), feedback=seen_page, resolve=openable, needs_approval=asks_to_open, success=lambda value: not value.problem)
PLAN = Tool(
    "update_plan", "Plan", "Show the user your plan for work with three or more steps, and note what research found. Send the whole list again when a step changes.",
    PlanArguments, PlanResult, update_plan, permission=PERMISSION, side_effects=True, activity="Planning",
    limits=ToolLimits(timeout=2, argument_bytes=20_000, result_bytes=12_000), feedback=lambda value: value.note or "Plan shown to the user.")

def tools_for(access: str) -> tuple[Tool, ...]:
    """A read-only chat is not even told about the rest."""
    browser = core_browser.found() is not None
    return tuple(tool for tool in CORE_TOOLS if (browser or tool is not VIEW) and (access != "read" or tool.name not in ("write_file", "edit_file", "run_command", "background_program", "view_page")))


READERS = ("list_files", "find_files", "search_text", "read_file")
CHANGERS = ("write_file", "edit_file")
CORE_TOOLS = (LIST, FIND, SEARCH_FILES, READ_FILE, WRITE, EDIT, RUN, PROGRAM, VIEW, PLAN, *WEB)


# Undo --------------------------------------------------------------------------------------------------------------

def tidy_backups(root: Path):
    """Backups are for second thoughts, not an archive."""
    with suppress(OSError):
        for folder in root.iterdir():
            if folder.is_dir() and not folder.is_symlink():
                old = time() - folder.stat().st_mtime > KEEP_BACKUPS
                # Copies from around a command are only left over when Core was cut off.
                shutil.rmtree(folder if old else folder / "before", ignore_errors=True)


def undo(folder: Path) -> dict[str, list[str]]:
    """Put back what one reply changed. A file that someone changed later stays as it is."""
    try:
        index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AppError("The original files of this reply are no longer available.", 404) from None
    restored, skipped, made = [], [], set()
    for item in index:
        path = Path(item["path"])
        try:
            if item["after"] == GONE:
                continue
            if Path(os.path.realpath(path)) != path or not path.is_file() or mark(path.read_bytes()) != item["after"]:
                skipped.append(str(path))
                continue
            if item["copy"]:
                shutil.copy2(path, folder / f"undone-{len(restored)}-{path.name}")
                path.write_bytes((folder / item["copy"]).read_bytes())
            else:
                # A new file moves next to the backups instead of being deleted.
                shutil.move(str(path), str(folder / f"removed-{len(restored)}-{path.name}"))
                made.update(item.get("made", []))
            restored.append(str(path))
        except OSError:
            skipped.append(str(path))
    for place in sorted(made, key=len, reverse=True):
        with suppress(OSError):
            os.rmdir(place)     # Only removes a folder that is empty.
    # Deleted files come last, because something new may have taken their place until now.
    for item in index:
        path = Path(item["path"])
        if item["after"] != GONE:
            continue
        try:
            if os.path.lexists(path) or Path(os.path.realpath(path)) != path:
                skipped.append(str(path))
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((folder / item["copy"]).read_bytes())
            restored.append(str(path))
        except OSError:
            skipped.append(str(path))
    if restored:
        left = [item for item in index if item["path"] in skipped]
        (folder / "index.json").write_text(json.dumps(left), encoding="utf-8")
    return {"restored": restored, "skipped": skipped}
