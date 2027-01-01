"""The Git state of a Core chat's folder for the user: what changed, and a commit when they press the button.

The model has its own way to Git, through commands that the user allows. Nothing here runs by itself. Settings of an unknown project must
not start programs when somebody only looks at it, so watchers, hooks, pagers, filters and outside diff programs are off for looking. A commit runs
the project's hooks as it would in a terminal, because the user asked for it."""
import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import system
from .contracts import AppError
from .core_tools import SECRET_FILES, SECRET_NAMES

FILES = 300
DIFF = 200_000
SAFE = ("-c", "core.fsmonitor=false", "-c", "core.pager=cat", "-c", "core.quotePath=false")


def run(folder: Path, *args, looking=True, seconds=15, input=None, settings=None) -> subprocess.CompletedProcess:
    git = shutil.which("git")
    if not git:
        raise AppError("Git is not installed on this PC.", 404)
    quiet = (*SAFE, "-c", f"core.hooksPath={os.devnull}") if looking else ("-c", "core.fsmonitor=false")
    kept = {key: value for key, value in os.environ.items() if not key.upper().startswith(("CORE_", "WORKBENCH_", "GIT_"))}
    try:
        return subprocess.run([git, *quiet, *args], cwd=folder, capture_output=True, timeout=seconds, creationflags=system.QUIET,
                              **({"input": input} if input is not None else {"stdin": subprocess.DEVNULL}),
                              env=kept | {"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "GIT_EDITOR": "true"} | ({"GIT_OPTIONAL_LOCKS": "0"} if looking else {}) | (settings or {}))
    except subprocess.TimeoutExpired:
        raise AppError("Git did not answer in time.", 504) from None
    except OSError:
        raise AppError("Git could not start in this folder.", 409) from None


def unfiltered(folder: Path) -> dict:
    """Switches off the filters that the project's own settings define: Git would start them to compare a file. Those of the user stay, such as
    Git LFS. They go through the environment, because a name with "=" in it would slip through an option."""
    done = run(folder, "config", "--show-scope", "--name-only", "-z", "--get-regexp", r"^filter\..*\.(clean|smudge|process|required)$")
    parts = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    names = [name for scope, name in zip(parts[::2], parts[1::2]) if scope in ("local", "worktree")]
    settings = {"GIT_CONFIG_COUNT": str(len(names))} if names else {}
    for n, name in enumerate(names):
        settings |= {f"GIT_CONFIG_KEY_{n}": name, f"GIT_CONFIG_VALUE_{n}": "false" if name.endswith(".required") else ""}
    return settings


def said(done) -> str:
    return " ".join((done.stderr or done.stdout).decode("utf-8", "replace").split())[:400]


STATES = {"A": "new", "?": "new", "D": "deleted", "C": "new", "U": "conflict"}


def private(name: str) -> bool:
    """Files that often hold passwords or keys are not chosen for a commit by themselves."""
    return name.lower() in SECRET_FILES or bool(SECRET_NAMES.fullmatch(name))


def status(folder: Path) -> dict:
    """Everything that is not committed below the folder."""
    safe = unfiltered(folder)
    done = run(folder, "status", "--porcelain=v2", "--branch", "--untracked-files=all", "--no-renames", "--ignore-submodules=dirty", "-z", "--", ".", settings=safe)
    if done.returncode:
        if b"not a git repository" in done.stderr:
            return {"repository": False, "branch": "", "files": [], "more": 0, "ahead": 0, "behind": 0}
        raise AppError("Git: " + said(done), 409)
    found = {"repository": True, "branch": "", "files": [], "more": 0, "ahead": 0, "behind": 0}
    parts = done.stdout.decode("utf-8", "replace").split("\0")
    files = []
    for part in parts:
        if part.startswith("# branch.head "):
            found["branch"] = part[14:]
        elif part.startswith("# branch.ab "):
            ahead, behind = part[12:].split()
            found["ahead"], found["behind"] = int(ahead), -int(behind)
        elif part.startswith("1 "):
            _, marks, *_, path = part.split(" ", 8)
            files.append((path, STATES.get(marks[1] if marks[1] != "." else marks[0], "changed")))
        elif part.startswith("u "):
            files.append((part.split(" ", 10)[10], "conflict"))
        elif part.startswith("? "):
            files.append((part[2:], "new"))
    top = Path(run(folder, "rev-parse", "--show-toplevel").stdout.decode("utf-8", "replace").strip() or folder)
    counts = {}
    numbers = run(folder, "diff", "--numstat", "-z", "--no-renames", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty", "HEAD", "--", ".", settings=safe)
    for line in numbers.stdout.decode("utf-8", "replace").split("\0") if numbers.returncode == 0 else ():
        if match := re.match(r"(\d+|-)\t(\d+|-)\t(.+)", line, re.S):
            counts[match[3]] = tuple(0 if n == "-" else int(n) for n in match.groups()[:2])
    for path, state in files[:FILES]:
        added, removed = counts.get(path, (0, 0))
        if state == "new" and path not in counts:
            try:
                raw = (top / path).read_bytes() if (top / path).stat().st_size < 1_000_000 else b""
                added = 0 if b"\0" in raw[:8000] else raw.count(b"\n") + (bool(raw) and not raw.endswith(b"\n"))
            except OSError:
                added = 0
        found["files"].append({"path": path, "state": state, "added": added, "removed": removed, "private": private(Path(path).name)})
    found["more"] = max(0, len(files) - FILES)
    return found


def known(folder: Path, paths) -> tuple[Path, list[str]]:
    """Only files that Git itself lists as changed can be shown or committed."""
    listed = {file["path"] for file in status(folder)["files"]}
    if wrong := [path for path in paths if path not in listed]:
        raise AppError(f"{wrong[0]} has no changes any more.", 409)
    return Path(run(folder, "rev-parse", "--show-toplevel").stdout.decode("utf-8", "replace").strip()), list(paths)


def difference(folder: Path, path: str) -> dict:
    top, _ = known(folder, [path])
    literal = f":(top,literal){path}"
    done = run(folder, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=dirty", "HEAD", "--", literal, settings=unfiltered(folder))
    text = done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""
    if not text:
        # Files that Git does not know yet, or a repository without a commit.
        place = top / path
        try:
            raw = place.read_bytes()[:DIFF] if place.is_file() and not place.is_symlink() else b""
        except OSError:
            raw = b""
        text = "Binary file" if b"\0" in raw[:8000] else "".join(f"+{line}\n" for line in raw.decode("utf-8", "replace").splitlines())
    return {"path": path, "diff": text[:DIFF], "cut": len(text) > DIFF}


def commit(folder: Path, message: str, paths: list[str]) -> dict:
    """Commits the chosen files as they are on disk. What else was staged stays staged."""
    message = message.strip()
    if not message:
        raise AppError("Write a message for the commit.", 422)
    if not paths:
        raise AppError("Choose at least one file.", 422)
    top, paths = known(folder, paths)
    def named(some):
        return "\0".join(f":(top,literal){path}" for path in some).encode()
    def stage(what, some, *more):
        return run(folder, *what, "--pathspec-from-file=-", "--pathspec-file-nul", *more, looking=False, seconds=120, input=named(some))
    # New files have to be known to Git before they can be named in a commit.
    tracked = run(folder, "ls-files", "-z", "--full-name", "--", ":(top)").stdout.decode("utf-8", "replace").split("\0")
    new = sorted(set(paths) - set(tracked) - {path for path in paths if not os.path.lexists(top / path)})
    if new and (done := stage(("add", "--intent-to-add"), new)).returncode:
        raise AppError("Git: " + said(done), 409)
    done = stage(("commit", "--only", "-m", message), paths)
    if done.returncode and new:
        stage(("reset", "-q"), new)
    if done.returncode:
        text = said(done)
        if "tell me who you are" in text or "user.email" in text:
            text = "Git does not know your name yet. Set user.name and user.email once in a terminal."
        raise AppError("Git: " + text, 409)
    made = run(folder, "log", "-1", "--format=%h%x00%s")
    short, title = (made.stdout.decode("utf-8", "replace").strip().split("\0") + [""])[:2]
    return {"commit": short, "title": title, "files": len(paths)}


def branches(folder: Path) -> list[str]:
    done = run(folder, "for-each-ref", "--sort=-committerdate", "--count=40", "--format=%(refname:short)", "refs/heads")
    return [name for name in done.stdout.decode("utf-8", "replace").splitlines() if name]


def switch(folder: Path, name: str, new: bool) -> dict:
    """Git refuses by itself when a switch would overwrite uncommitted work."""
    name = name.strip()
    if name.startswith("-") or run(folder, "check-ref-format", "--branch", name).returncode:
        raise AppError("That is no valid name for a branch.", 422)
    if not new and name not in branches(folder):
        raise AppError("There is no branch with that name.", 404)
    done = run(folder, "switch", *(("-c", name) if new else ("--no-guess", name)), looking=False, seconds=60)
    if done.returncode:
        raise AppError("Git: " + said(done), 409)
    return status(folder)


async def later(work, *args):
    return await asyncio.to_thread(work, *args)
