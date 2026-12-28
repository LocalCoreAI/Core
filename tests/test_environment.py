"""Checks that cannot mean anything must not run, ask for approval or trigger a repair."""
import asyncio
from pathlib import Path

import pytest

from backend import sandbox
from backend.contracts import Settings
from backend.environment import environment_limit, interactive
from backend.python_tool import PYTHON, PythonArguments, execute_python, precheck, window_check
from backend.tool_registry import ToolContext, ToolFailure
from backend.tool_routing import DISPLAY_NOTICE, select_tools

SNAKE = (Path(__file__).parent / "fixtures/terminal_snake.txt").read_text(encoding="utf-8")
WINDOW = "import tkinter as tk\n\ndef main():\n    tk.Tk().mainloop()\n\nif __name__ == '__main__':\n    main()\n"
wasi = pytest.mark.skipif(not sandbox.wasi_installed(), reason="needs installed Core WASI assets")


def context(request="write a snake game in python", **values):
    result = ToolContext(Settings(), request=request, **values)
    result.checking_answer = True
    return result


def check(code, ctx=None, **values):
    ctx = ctx or context()
    return asyncio.run(execute_python(PythonArguments(code=code, **values), ctx)), ctx


@pytest.mark.parametrize("text,checked", [
    ("write a snake game in python", True), ("create a 2d snake game in python", True),
    ("write a snake game in python with pygame", False), ("Write a Python clock with tkinter", True),
    ("Write Tetris in Python as a game", True), ("write a pong clone in python using curses", False),
    ("Write a snake game in Python with unit tests", True),
    ("Write a Python function for Conway's game of life", True),
    ("Write a python script that solves a game theory matrix", True),
    ("Write a Python function that merges intervals", True),
])
def test_only_checkable_requests_reach_the_sandbox(text, checked, monkeypatch):
    async def ready():
        return None
    monkeypatch.setitem(PYTHON.__dict__, "availability", ready)
    settings = Settings(verification="auto", auto_verify=True, tool_permissions=("sandbox_python",))
    selection = asyncio.run(select_tools(text, None, settings, (), True))
    assert bool(selection.answer_tool) is checked
    assert (selection.check_notice == DISPLAY_NOTICE) is not checked


def test_interactive_programs_are_recognized():
    assert interactive(SNAKE) == ("an interactive terminal", False)
    assert interactive(WINDOW) == ("a window", True)
    assert interactive("# import tkinter\nprint('import curses')") is None
    assert interactive("def broken(:") is None


PYGAME = WINDOW.replace("tkinter as tk", "pygame").replace("tk.Tk().mainloop()", "pygame.init()")


def test_other_toolkits_are_settled_without_running():
    report = precheck({"code": PYGAME}, context())
    assert (report.status, report.method) == ("untested", "unavailable")
    assert "did not run it" in report.detail
    for code in (SNAKE, WINDOW, "print(1)"):
        assert precheck({"code": code}, context()) is None
    assert precheck({"code": PYGAME}, context(trusted_tests="assert True")) is None


def test_syntax_error_needs_no_approval():
    # ast.parse accepts this program. Only compiling it finds the mistake.
    code = "def f():\n    game = 1\n    def g():\n        print(game)\n        nonlocal game\n    g()\n"
    report = precheck({"code": code}, context())
    assert (report.status, report.method) == ("failed", "compile")
    assert "line 5" in report.detail and "nonlocal" in report.detail


def test_model_call_is_told_why(monkeypatch):
    async def never(*_):
        raise AssertionError("must not run")
    monkeypatch.setattr(sandbox, "run_python", never)
    with pytest.raises(ToolFailure) as error:
        check(PYGAME)
    assert error.value.code == "unavailable_environment"


GAME = '''
import random
import tkinter as tk
from collections import deque
from tkinter import font, messagebox

class Game(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Snake")
        self.items = ["names a program may use itself"]
        self.text = tk.StringVar(value="Score 0")
        tk.Label(self, textvariable=self.text, font=font.Font(size=12)).pack()
        self.canvas = tk.Canvas(self, width=400, height=400, bg="black", highlightthickness=0)
        self.canvas.pack()
        self.bind("<Key>", self.key)
        tk.Button(self, text="New", command=self.restart).pack(side=tk.LEFT)
        self.restart()
        self.tick()

    def restart(self):
        self.snake = deque([(5, 5), (4, 5), (3, 5)])
        self.step, self.score, self.food = (1, 0), 0, (8, 5)

    def key(self, event):
        self.step = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.get(event.keysym, self.step)

    def tick(self):
        head = ((self.snake[0][0] + self.step[0]) % 20, (self.snake[0][1] + self.step[1]) % 20)
        if head in BODY:
            self.restart()
        self.snake.appendleft(head)
        if head == self.food:
            self.score += 1
            self.food = (random.randrange(20), random.randrange(20))
        else:
            self.snake.pop()
        self.canvas.delete("all")
        for x, y in self.snake:
            self.canvas.create_rectangle(x * 20, y * 20, x * 20 + 20, y * 20 + 20, fill="green")
        self.text.set(f"Score {self.score}")
        self.after(100, self.tick)

if __name__ == "__main__":
    Game().mainloop()
'''


@wasi
def test_window_game_is_played():
    result, ctx = check(GAME.replace("BODY", "self.snake"))
    assert (ctx.verification.status, ctx.verification.method) == ("partially_verified", "window_simulation"), ctx.verification.detail
    assert "Ran 400 steps" in ctx.verification.detail and "cannot see" in ctx.verification.detail
    assert PYTHON.success(result)


@wasi
def test_window_game_crash_is_found():
    # A real answer from the model. The window opened, then every move raised.
    result, ctx = check(GAME.replace("BODY", "self.snake[:-1]"))
    assert ctx.verification.status == "failed" and not PYTHON.success(result)
    assert "TypeError" in ctx.verification.detail and "candidate.py" in ctx.verification.detail


@wasi
@pytest.mark.parametrize("code,expected", [
    ("import tkinter as tk\nroot=tk.Tk()\nroot.no_such_call()\n", False),
    ("import tkinter as tk, time\nroot=tk.Tk()\nwhile True:\n    root.update()\n    time.sleep(.02)\n", True),
    ("from tkinter import *\nfrom tkinter import ttk\nr=Tk()\nttk.Button(r,text='x',command=r.destroy).pack(side=LEFT)\nr.mainloop()\n", True),
    ("import tkinter as tk\nr=tk.Tk()\nc=tk.Canvas(r)\nc.create_line('a','b')\nr.mainloop()\n", None),
    ("import tkinter, sys\ntkinter.Tk().destroy()\nsys.exit(3)\n", False),
])
def test_simulated_window_outcomes(code, expected):
    assert asyncio.run(window_check(code, {}))[0] is expected


@pytest.mark.parametrize("error,request_text,expected", [
    ("Traceback\nEOFError: EOF when reading a line", "", "keyboard input"),
    ("ModuleNotFoundError: No module named '_curses'", "", "the curses module"),
    ("ModuleNotFoundError: No module named 'numpy'", "use numpy", "the numpy module"),
    ("ModuleNotFoundError: No module named 'numpy'", "sum a list", None),
    ("ModuleNotFoundError: No module named 'tkinter'\nAssertionError: 2 != 3", "", None),
    ("AssertionError: 2 != 3", "", None), ("", "", None),
])
def test_environment_limits_never_hide_real_failures(error, request_text, expected):
    assert environment_limit(error, request_text) == expected


# The reported program is sound, but two of its own tests place the snake backwards.
FIXED_TESTS = SNAKE.replace("g.snake = [(0, 0), (1, 0), (2, 0)]", "g.snake = [(2, 0), (1, 0), (0, 0)]").replace(
    "        self.g.snake = [(2, 2), (1, 2), (0, 2)]\n        self.g.direction = RIGHT\n        self.g.food = (4, 4)\n"
    "        self.g.step(); self.g.step(); self.g.step()\n        self.assertTrue(self.g.game_over)\n        self.g.reset()",
    "        self.g.game_over = True\n        self.g.reset()")


@wasi
def test_reported_snake_game_runs_its_tests_not_the_game():
    result, ctx = check(SNAKE)
    assert ctx.verification.status == "failed" and "failures=2" in ctx.verification.detail
    assert "curses is unavailable" not in result.stdout + ctx.verification.detail
    assert FIXED_TESTS.count("game_over = True\n        self.g.reset()") == 1
    result, ctx = check(FIXED_TESTS)
    assert ctx.verification.status == "partially_verified", ctx.verification.detail
    assert "15 tests passed" in ctx.verification.detail and "interactive terminal" in ctx.verification.detail
    assert result.exit_code == 0 and PYTHON.success(result)


@wasi
def test_broken_game_logic_still_fails():
    broken = FIXED_TESTS.replace("self.score += 1", "self.score += 2")
    assert broken != FIXED_TESTS
    result, ctx = check(broken)
    assert ctx.verification.status == "failed" and not PYTHON.success(result)


@wasi
def test_keyboard_program_is_not_a_failure():
    result, ctx = check("name = input('Name? ')\nprint(name)")
    assert ctx.verification.status == "untested" and "keyboard input" in ctx.verification.detail
    assert PYTHON.success(result)
    _, ctx = check("def add(a, b):\n    return a + b\n\ndef test_add():\n    assert add(1, 2) == 4\n\ninput()")
    assert ctx.verification.status in ("failed", "untested")


@wasi
def test_ordinary_crash_is_still_a_failure():
    result, ctx = check("print(1 / 0)")
    assert ctx.verification.status == "failed" and not PYTHON.success(result)
