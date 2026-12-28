"""What the isolated checker cannot provide. Parsing only. Nothing here runs a program."""
import ast
import re
import sys
import warnings

WINDOW = frozenset({"tkinter", "turtle", "pygame", "pyglet", "arcade", "kivy", "wx", "customtkinter",
                    "PyQt5", "PyQt6", "PySide2", "PySide6", "pyray", "ursina"})
TERMINAL = frozenset({"curses", "msvcrt", "termios", "tty", "pty"})


def syntax_problem(source: str) -> str | None:
    """Compile without executing. This also finds errors that parsing alone accepts."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(source, "candidate.py", "exec", dont_inherit=True)
    except SyntaxError as error:
        line = f"\n    {error.text.strip()}" if error.text else ""
        return f"File \"candidate.py\", line {error.lineno}{line}\n{type(error).__name__}: {error.msg}"
    except (RecursionError, ValueError, OverflowError, MemoryError):
        return None
    return None


def _names(node):
    if isinstance(node, ast.Import):
        return [alias.name.partition(".")[0] for alias in node.names]
    if isinstance(node, ast.ImportFrom) and not node.level:
        return [(node.module or "").partition(".")[0]]
    return []


def interactive(source: str) -> tuple[str, bool] | None:
    """Return what the program needs and whether importing it already requires that."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError, OverflowError):
        return None
    used = {name for node in ast.walk(tree) for name in _names(node)}
    unguarded = {name for node in tree.body for name in _names(node)}
    for modules, label in ((WINDOW, "a window"), (TERMINAL, "an interactive terminal")):
        if used & modules:
            return label, bool(unguarded & (WINDOW | TERMINAL))
    return None


def simulated_window(source: str) -> bool:
    """Only tkinter has a stand-in. Other toolkits cannot be exercised here."""
    try:
        used = {name for node in ast.walk(ast.parse(source)) for name in _names(node)}
    except (SyntaxError, RecursionError, ValueError, OverflowError):
        return False
    return used & (WINDOW | TERMINAL) == {"tkinter"}


def environment_limit(error: str, request: str = "") -> str | None:
    """Recognize a failure caused by the checker, not by the program."""
    lines = [line.strip() for line in error.strip().splitlines() if line.strip()]
    # Test runners add a short summary after the exception.
    faults = [line for line in lines if re.match(r"[A-Za-z_.]*(?:Error|Exception)\b", line)]
    if not faults:
        return None

    def reason(line):
        if line.startswith("EOFError: EOF when reading a line"):
            return "keyboard input"
        if line.startswith("RuntimeError: can't start new thread"):
            return "threads"
        if match := re.match(r"ModuleNotFoundError: No module named '([\w.]+)'", line):
            name = match[1].partition(".")[0]
            # An unrequested package breaks the standard library rule and is worth correcting.
            if name in sys.stdlib_module_names or name in WINDOW or re.search(rf"\b{re.escape(name)}\b", request, re.I):
                return f"the {name.lstrip('_')} module"
        return None

    reasons = [reason(line) for line in faults]
    # One genuine failure is enough to keep the whole result a failure.
    return reasons[0] if all(reasons) else None
