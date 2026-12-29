"""What a command changes in the folder of a chat, so that Core can list it and undo it.

Core's own file tools know what they change. A command can touch anything, so the folder is compared before and after it.
Before a command that may write, the files are copied. Afterwards only the originals of changed files are kept."""
import hashlib
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from time import monotonic
from uuid import uuid4

SCAN_SECONDS, COPY_SECONDS, COUNT_SECONDS = 3, 4, 2     # what one command may wait for this
MOST_FILES = 40_000
COPY_BYTES, COPY_TOTAL = 10_000_000, 200_000_000
HASH_BYTES = 100_000_000
FREE_BYTES = 2_000_000_000                 # left alone on a full drive
SHOWN = 100

# Only commands made of these need no copies. Anything that could write, start a program or run a block does.
READS = re.compile(r"\s*(?:get-(?:childitem|content|item|location|date|command|filehash|process)|select-(?:string|object)|test-path|measure-object|sort-object|"
                   r"format-(?:table|list)|git\s+(?:status|log|show|diff)|ls|dir|gci|cat|gc|type|rg|grep|findstr|echo|write-(?:host|output)|pwd|cd|set-location)\b", re.I)


def only_reads(command: str) -> bool:
    if re.search(r"[>({`]|--output|--ext-diff|--pre\b", command):
        return False
    parts = [part for part in re.split(r"[;|&\n]+", command) if part.strip()]
    return bool(parts) and all(READS.match(part) for part in parts)


@dataclass
class Touched:
    path: Path
    state: str                    # created, changed or deleted
    copy: Path | None = None      # the original, while it lies with the temporary copies
    before: str | None = None     # hash of the original
    after: str | None = None      # hash of the file now. None when it is too large to compare.
    added: int = 0
    removed: int = 0


def digest(path: Path) -> str | None:
    """None for a file that is too large or cannot be read."""
    with suppress(OSError):
        if path.stat().st_size <= HASH_BYTES:
            with path.open("rb") as file:
                return hashlib.file_digest(file, "sha256").hexdigest()
    return None


def counted(old: Path | None, new: Path | None) -> tuple[int, int]:
    """Added and removed lines of a text file. Nothing for other files."""
    sides = []
    for path in (old, new):
        if path is None:
            sides.append([])
            continue
        try:
            raw = path.read_bytes() if path.stat().st_size <= 1_000_000 else b"\0"
        except OSError:
            return 0, 0
        if b"\0" in raw[:8192]:
            return 0, 0
        sides.append(raw.splitlines())
    before, after = sides
    if not before or not after:
        return len(after), len(before)
    if len(before) * len(after) > 4_000_000:
        return 0, 0
    added = removed = 0
    for kind, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if kind != "equal":
            added, removed = added + d - c, removed + b - a
    return added, removed


class Watch:
    """The files of one folder during one reply."""
    def __init__(self, folder: Path, store: Path, closed: set[str], own: Path, private):
        self.folder, self.store, self.closed, self.private = folder, store, closed, private
        self.own = str(own).lower()                           # Core's data, in case it lies in here
        self.files: dict[str, tuple[Path, int, int]] = {}
        self.folders: set[str] = set()
        self.whole = False                                    # whether the folder was small enough to see all of it
        self.copies: dict[str, tuple[Path, int, int]] = {}    # copy, size and time of the original
        self.used = 0

    def scan(self):
        files, folders, waiting, until = {}, {str(self.folder).lower()}, [str(self.folder)], monotonic() + SCAN_SECONDS
        whole = True
        while waiting:
            if len(files) > MOST_FILES or monotonic() > until:
                return files, folders, False
            try:
                with os.scandir(waiting.pop()) as found:
                    for entry in found:
                        if entry.is_symlink() or entry.is_junction() or entry.path.lower() == self.own:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            folders.add(entry.path.lower())
                            if entry.name.lower() not in self.closed:
                                waiting.append(entry.path)
                        else:
                            stat = entry.stat(follow_symlinks=False)
                            files[entry.path.lower()] = Path(entry.path), stat.st_size, stat.st_mtime_ns
            except OSError:
                whole = False
        return files, folders, whole

    def before(self, copy: bool):
        self.files, self.folders, self.whole = self.scan()
        if copy:
            self.copy()

    def copy(self):
        """Newest first: those are the files someone works on."""
        until = monotonic() + COPY_SECONDS
        missing = [(key, *entry) for key, entry in self.files.items()
                   if entry[1] <= COPY_BYTES and (key not in self.copies or self.copies[key][1:] != entry[1:]) and not self.private(entry[0])]
        if not missing:
            return
        self.store.mkdir(parents=True, exist_ok=True)
        room = min(COPY_TOTAL - self.used, shutil.disk_usage(self.store).free - FREE_BYTES)

        def one(item):
            key, path, size, changed = item
            if monotonic() > until:
                return None
            target = self.store / uuid4().hex
            try:
                shutil.copyfile(path, target)
                now = path.stat()
                if (now.st_size, now.st_mtime_ns) == (size, changed):
                    return key, target, size, changed
            except OSError:
                pass
            with suppress(OSError):
                target.unlink(missing_ok=True)
            return None

        chosen = []
        for item in sorted(missing, key=lambda item: -item[3]):
            if item[2] <= room:
                room -= item[2]
                chosen.append(item)
        with ThreadPoolExecutor(8) as pool:
            for done in pool.map(one, chosen):
                if done:
                    self.forget(done[0])
                    self.copies[done[0]] = done[1:]
                    self.used += done[2]

    def forget(self, key: str):
        if old := self.copies.pop(key, None):
            self.used -= old[1]
            with suppress(OSError):
                old[0].unlink(missing_ok=True)

    def take(self, item: Touched, target: Path):
        """Keep the original for good."""
        os.replace(item.copy, target)
        self.used -= self.copies.pop(str(item.path).lower())[1]

    def after(self) -> list[Touched]:
        now, _, _ = self.scan()
        until = monotonic() + COUNT_SECONDS
        found = []
        for key, (path, size, changed) in self.files.items():
            current = now.get(key)
            if current is None:
                # The second look may have ended early, so the file itself decides.
                with suppress(OSError):
                    stat = path.stat()
                    current = (path, stat.st_size, stat.st_mtime_ns) if path.is_file() else None
            if current and current[1:] == (size, changed):
                continue
            held = self.copies.get(key)
            copy = held[0] if held and held[1:] == (size, changed) else None
            item = Touched(path, "changed" if current else "deleted", copy, digest(copy) if copy else None, digest(path) if current else None)
            if current and copy and item.before == item.after:
                continue   # Saved again with the same content.
            if copy and monotonic() < until:
                item.added, item.removed = counted(copy, path if current else None)
            found.append(item)
        if self.whole:
            for key, (path, _, _) in now.items():
                if key not in self.files:
                    item = Touched(path, "created", after=digest(path))
                    item.added = counted(None, path)[0] if monotonic() < until else 0
                    found.append(item)
        return found

    def close(self):
        shutil.rmtree(self.store, ignore_errors=True)
