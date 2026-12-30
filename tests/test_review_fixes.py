"""Findings of the Alpha 7 review: Python on request, calculator messages, and clean command output."""
import asyncio
import json
import sys
from dataclasses import replace

import pytest

from backend import core_files, core_tools  # noqa: F401
from backend.builtin_tools import CalculatorArguments, calculate
from backend.contracts import Settings
from backend.core_tools import unwrapped
from backend.tool_registry import ToolFailure, ToolRegistry
from backend.tool_routing import select_tools
from backend.tools import REGISTRY
from test_core_agent import context, place, run, windows  # noqa: F401

SQUARES = "Use Python to compute the sum of squares of even integers from 1 through 100 inclusive."


def registry_with_python(ready=True):
    async def state():
        return None if ready else "Python is not set up."
    return ToolRegistry([replace(tool, availability=state) if tool.name == "python" else tool for tool in REGISTRY.tools.values()])


def offered(text):
    registry = registry_with_python()
    settings = Settings(verification="auto", tool_permissions=("sandbox_python",))
    selection = asyncio.run(select_tools(text, "default", settings, (), True, registry=registry))
    return "python" in [tool.name for tool in selection.offered]


@pytest.mark.parametrize("text,expected", [
    (SQUARES, True),
    (SQUARES + " Then state the result and the day of the week 45 days from today.", True),
    ("Calculate the primes under 100 with Python", True),
    ("How do I use Python to compute a mean?", False),
    ("Don't use Python to compute 2+2", False),
    ("Compute 5 factorial without Python", False),
    ("Count the words in a python script", False),
    ("Use Python to write a poem", False),
])
def test_python_is_offered_when_asked_for(text, expected):
    assert offered(text) is expected


@pytest.mark.parametrize("expression,value", [
    ("sum(n**2 for n in range(2,101,2))", "171700"), ("4 * (50*51*101//6)", "171700"), ("-7//2", "-4"),
    ("a = sum(n for n in range(1, 4))\nb = a // 4", "a = 6\nb = 1"),
])
def test_the_calculator_reads_series_and_whole_division(expression, value):
    assert str(calculate(CalculatorArguments(expression=expression))) == value


@pytest.mark.parametrize("expression,reason", [
    ("sum([n for n in range(3)])", "need Python"), ("len(3)", "len(3) is not supported"), ("1/0", "Division by zero"),
    ("sum(n for n in range(10**9))", "5,000 terms"), ("sum(n for n in range(9) if n)", "no condition"),
    ("sum(n for n in range(1, 9, 0))", "step other than 0"),
])
def test_the_calculator_says_what_is_wrong(expression, reason):
    with pytest.raises(ToolFailure) as failure:
        calculate(CalculatorArguments(expression=expression))
    assert reason in str(failure.value)


@windows
def test_error_output_of_a_passing_program_is_not_an_error(tmp_path, place):  # noqa: F811
    made = context(place, "full", backups=tmp_path / "backup")[0]
    code = "import sys; print('.' * 150, file=sys.stderr); print('Ran 2 tests', file=sys.stderr); print('OK', file=sys.stderr)"
    record, _ = run(made, "run_command", command=f"& '{sys.executable}' -c \"{code}\" 2>&1")
    result = json.loads(record.output)
    shown = result["output"] + result["errors"]
    assert result["exit_code"] == 0 and "NativeCommandError" not in shown and "CategoryInfo" not in shown
    assert "Ran 2 tests" in shown and "OK" in shown and "." * 60 in shown


@windows
def test_real_powershell_errors_stay(tmp_path, place):  # noqa: F811
    made = context(place, "full", backups=tmp_path / "backup")[0]
    record, _ = run(made, "run_command", command="Get-Item missing.txt")
    result = json.loads(record.output)
    assert result["exit_code"] == 1 and "missing.txt" in result["errors"] and "ObjectNotFound" in result["errors"]


def test_text_that_only_mentions_the_wrapper_is_kept():
    text = "A guide to NativeCommandError\npython : hello\n"
    assert unwrapped(text) == text
