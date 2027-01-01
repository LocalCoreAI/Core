"""What Core knows about its own work, taken from what really ran.

The model says when it believes it is done. This ledger says what supports that: which code changed, which checks ran
after the last change, what they counted, and what failed. It also decides which work deserves a second reader."""
import ast
import json
import re
import tomllib
import warnings
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import PureWindowsPath

from .contracts import TestCount, ToolRun

CODE = {".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".rs", ".go", ".java", ".kt", ".cs", ".c", ".h", ".cc", ".cpp", ".hpp",
        ".rb", ".php", ".swift", ".lua", ".ps1", ".psm1", ".sh", ".bat", ".cmd", ".sql", ".vue", ".svelte", ".html"}

TEST_COMMAND = re.compile(
    r"\b(?:pytest|unittest|nosetests|tox|nox|jest|vitest|mocha|rspec|phpunit|ctest|invoke-pester|"
    r"cargo\s+(?:\S+\s+)?(?:test|nextest)|go\s+test|dotnet\s+test|deno\s+test|bun\s+test|node\s+--test|"
    r"(?:npm|pnpm|yarn)\s+(?:run\s+)?test|mvnw?\s+(?:\S+\s+)*test|gradlew?\s+(?:\S+\s+)*test)\b|\btest_\w+\.py\b|\w+_test\.py\b", re.I)
BUILD_COMMAND = re.compile(
    r"\b(?:cargo\s+(?:build|check|clippy)|tsc|mypy|pyright|ruff|flake8|eslint|py_compile|compileall|msbuild|dotnet\s+build|"
    r"go\s+(?:build|vet)|cmake\s+--build|(?:npm|pnpm|yarn)\s+run\s+(?:build|lint|check|typecheck))\b", re.I)
# Commands that only look. They prove nothing about the code.
LOOK_COMMAND = re.compile(
    r"[\s(]*(?:get-\w+|select-(?:string|object)|test-path|measure-object|format-\w+|sort-object|where-object|out-\w+|git\s+(?:status|diff|log|show|branch|grep)|"
    r"ls|dir|cat|type|rg|grep|findstr|tree|where(?:\.exe)?|echo|write-(?:host|output)|pwd|cd|set-location|new-item|mkdir|copy-item|remove-item|move-item|"
    r"rm|del|cp|mv)\b", re.I)
# These say "nothing found" or "there are differences" with exit code 1.
ANSWERS_WITH_ONE = re.compile(r"(?:^|[;|&]\s*)(?:rg|grep|findstr|fc|git\s+grep|git\s+diff\s+(?:--exit-code|--quiet))\b[^;|&]*$", re.I)

RISKS = {
    "network": (re.compile(r"\b(?:urllib|requests\.|import requests|httpx|aiohttp|reqwest|axios|http\.client|HttpClient|WebClient|websocket|socket\.)|\bfetch\(", re.I),
                "Requests: redirects and links that lead to another host, a server that never answers, partial or wrong bodies, every kind of rate limit."),
    "credentials": (re.compile(r"\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|secret|authorization|bearer|credentials?|(?:refresh|session|bearer|csrf|api|github|id)_token)\b", re.I),
                    "Credentials: they must not reach another host, a log, an error message, a report or a file, whatever their format is."),
    "commands": (re.compile(r"\b(?:subprocess|os\.system|child_process|Command::new|Process\.Start|Invoke-Expression|shell\s*=\s*True)\b|\beval\(|\bexec\(", re.I),
                 "Commands: input with quotes, spaces, ; and & must stay data."),
    "files": (re.compile(r"\b(?:zipfile|tarfile|extractall|rmtree|os\.remove|unlink|send_file|remove_dir_all|os\.path\.join|joinpath)\b", re.I),
              "Paths: names with .., absolute paths and reserved names must not leave the intended folder. Nothing may be deleted by surprise."),
    "database": (re.compile(r"\b(?:sqlite3|\.cursor\(|execute\(|SELECT\s.+\sFROM|INSERT\s+INTO)", re.I),
                 "Database: values with quotes must stay data, and a failure in the middle must not leave half a change."),
    "parsing": (re.compile(r"\b(?:pickle|marshal|yaml\.load|json\.loads?|fromstring|JSON\.parse|serde_json|csv\.)", re.I),
                "Stored and received data: wrong types, missing fields, empty and damaged files, very large numbers."),
    "server": (re.compile(r"\b(?:flask|fastapi|django|express\(|http\.server|axum|actix|aspnet)\b", re.I),
               "Server: requests without rights, wrong methods, oversized and malformed bodies."),
}

# The user asks for security work or for more care than usual.
SECOND_LOOK = re.compile(r"\b(?:security|vulnerab\w+|audit\w*|double[- ]?check\w*|second (?:look|reading|opinion)|check (?:it|this|that|everything|your work) (?:twice|again|carefully|thoroughly))\b", re.I)


def is_code(path: str) -> bool:
    return PureWindowsPath(path).suffix.lower() in CODE


def is_test(path: str) -> bool:
    place = PureWindowsPath(path)
    return bool(re.match(r"test_|.*(?:_test|\.test|\.spec|tests)\.\w+$", place.name, re.I)) or bool({"tests", "test", "__tests__"} & {p.lower() for p in place.parts[:-1]})


def kind_of(command: str) -> str:
    if TEST_COMMAND.search(command):
        return "test"
    if BUILD_COMMAND.search(command):
        return "build"
    return "look" if all(LOOK_COMMAND.match(part) for part in re.split(r"[;|&\n]+", command) if part.strip(" ()")) else "run"


def tests_then_more(command: str) -> bool:
    """Whether another program ran after the only test run of a command. The exit code then belongs to that program."""
    parts = [part.strip() for part in re.split(r"[;\n]+", command) if part.strip()]
    tests = [n for n, part in enumerate(parts) if kind_of(part) == "test"]
    return len(tests) == 1 and any(kind_of(part) == "run" and not re.match(r"(?:echo|write-\w+|\$|\"|')", part, re.I) for part in parts[tests[0] + 1:])


def as_planned(command: str, code: int | None, expect=()) -> bool:
    """Whether a command ended the way it should. A test run succeeds only with 0, whatever was announced."""
    if code == 0:
        return True
    if code is None or kind_of(command) == "test":
        return False
    return code in expect or (code == 1 and bool(ANSWERS_WITH_ONE.search(command)))


def count_tests(output: str) -> tuple[int, int] | None:
    """Passed and failed tests in the output of common test programs."""
    ran = [int(n) for n in re.findall(r"^Ran (\d+) tests?\b", output, re.M)]
    if ran:
        bad = sum(int(n) for line in re.findall(r"^FAILED \((.+)\)", output, re.M) for n in re.findall(r"(?:failures|errors)=(\d+)", line))
        skipped = sum(int(n) for n in re.findall(r"skipped=(\d+)", output))
        return max(0, sum(ran) - bad - skipped), bad
    lines = [line for line in output.splitlines() if not re.match(r"\s*(?:Test Suites|Test Files|Snapshots):?", line)]
    text = "\n".join(lines)
    good = [int(n) for n in re.findall(r"\b(\d+) (?:passed|passing)\b", text)] + [int(n) for n in re.findall(r"\bPassed:\s*(\d+)", text)]
    bad = [int(n) for n in re.findall(r"\b(\d+) (?:failed|failing|errors?)\b", text)] + [int(n) for n in re.findall(r"\bFailed:\s*(\d+)", text)]
    return (sum(good), sum(bad)) if good or any(bad) else None


def trouble_line(output: str) -> str:
    """The line that names the problem, without details that change from run to run."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    named = [line for line in lines if re.search(r"(?:error|exception|failed|cannot|not found|denied)\b", line, re.I) and not re.match(r"FAILED \(|Ran \d+", line)]
    line = (named or lines or [""])[-1]
    return re.sub(r"0x[0-9a-f]+|\d+", "#", line)[:200]


def problem_in(path: str, text: str) -> str | None:
    """A mistake that makes a file unusable, found without running it."""
    suffix = PureWindowsPath(path).suffix.lower()
    try:
        if suffix in (".py", ".pyw"):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ast.parse(text.removeprefix("\ufeff"))
        elif suffix == ".json" and PureWindowsPath(path).name.lower() not in ("tsconfig.json", "jsconfig.json") and ".vscode" not in path:
            json.loads(text.removeprefix("\ufeff"))
        elif suffix == ".toml":
            tomllib.loads(text)
    except SyntaxError as error:
        return f"Syntax error in line {error.lineno}: {error.msg}."
    except json.JSONDecodeError as error:
        return f"Invalid JSON in line {error.lineno}: {error.msg}."
    except tomllib.TOMLDecodeError as error:
        return f"Invalid TOML: {error}."
    except (ValueError, RecursionError, MemoryError):
        return None
    return None


@dataclass
class Ledger:
    """One request. `facts` lives longer and travels with the chat."""
    facts: object
    request: str = ""
    code: Counter = field(default_factory=Counter)      # added lines by path, without tests
    tested_files: set = field(default_factory=set)      # test files the author wrote
    risks: set = field(default_factory=set)
    pieces: dict = field(default_factory=dict)          # the last texts written, by path
    progress: int = 0                                   # useful steps since the last plan
    researched: int = 0
    checked: str = ""                                   # best check after the last change: "", "run", "build" or "test"
    failing: dict = field(default_factory=dict)         # what is broken now, by subject
    errors: Counter = field(default_factory=Counter)
    recovered: int = 0
    nonzero: int = 0
    declined: bool = False

    def add(self, run: ToolRun, text: str = "") -> str | None:
        """Record one finished step. `text` is new code or command output. Returns advice when the same thing keeps failing."""
        inputs, value = run.inputs or {}, {}
        with suppress(ValueError):
            value = json.loads(run.output)
        value = value if isinstance(value, dict) else {}
        if run.error_code in ("denied", "approval_timeout"):
            self.declined |= run.name == "run_command"
            return None
        if run.ok and run.name != "update_plan":
            self.progress += 1
        if run.name in ("web_search", "read_page"):
            self.researched += run.ok
        elif run.name in ("write_file", "edit_file"):
            return self.change(str(value.get("path") or inputs.get("path")), run, value, text)
        elif value.get("program") is not None:
            return None     # A server that runs proves nothing about the code.
        elif run.name == "run_command" and "exit_code" in value | {"timed_out": 0} and (run.ok or run.error_code == "unsuccessful_result"):
            return self.command(str(inputs.get("command", inputs.get("preview", ""))), value, run.ok, text)
        return None

    def change(self, path, run, value, text):
        subject = ("edit", path.lower())
        if not run.ok:
            self.failing[subject] = run.error_code
            return self.again(f"{subject} {run.error_code}")
        self.settle(subject)
        if value.get("problem"):
            self.failing["syntax", path.lower()] = value["problem"]
        else:
            self.settle(("syntax", path.lower()))
        if not is_code(path):
            return None
        self.checked = ""
        if path not in self.facts.unchecked:
            self.facts.unchecked = [*self.facts.unchecked, path][-40:]
        if self.facts.tests:
            self.facts.tests["stale"] = True
        if is_test(path):
            self.tested_files.add(path)
            return None
        self.code[path] += int(value.get("added", 0))
        self.pieces[path] = [*self.pieces.get(path, []), text][-12:]
        self.risks |= {name for name, (pattern, _) in RISKS.items() if pattern.search(text)}
        return None

    def command(self, command, value, ok, output):
        kind, code = kind_of(command), value.get("exit_code")
        self.nonzero += code not in (0, None)
        counted = count_tests(output) if kind == "test" else None
        if kind == "test":
            nothing = counted == (0, 0) or bool(re.search(r"no tests ran|Ran 0 tests|running 0 tests\s*$", output))
            passed = bool(counted and counted[0] and not counted[1])
            ok = (ok or passed and tests_then_more(command)) and not (counted and counted[1]) and not nothing
            self.facts.tests = {"command": command[:300], "passed": counted[0] if counted else None, "failed": counted[1] if counted else None,
                                "ok": ok, "stale": False}
        subject = ("test",) if kind == "test" else ("command", " ".join(command.split())[:120].lower())
        if not ok:
            self.failing[subject] = trouble_line(output) or f"exit {code}"
            return self.again(trouble_line(output))
        self.settle(subject)
        if kind != "look":
            order = ("", "run", "build", "test")
            self.checked = max(self.checked, kind, key=order.index)
            self.facts.unchecked = []
        return None

    def settle(self, subject):
        if self.failing.pop(subject, None):
            self.recovered += 1

    def again(self, sign: str) -> str | None:
        if not sign:
            return None
        self.errors[sign] += 1
        if self.errors[sign] % 3:
            return None
        return ("[Core: the same failure came back for the third time. What you assume about its cause is wrong. Look at the exact text or "
                "state that fails, say what you expected and what is really there, then try a different fix.]")

    # Judging the work --------------------------------------------------------------------------------------------

    @property
    def lines(self) -> int:
        return sum(self.code.values())

    def deserves_reading(self) -> bool:
        """Only when the user asks for security work or a second look. Measured on 32 runs it repaired little for its time."""
        return bool(self.code and SECOND_LOOK.search(self.request))

    def gaps(self, may_run: bool) -> list[str]:
        """What the record does not support yet. Small edits without a check are left to the model's judgement."""
        found = []
        for subject, reason in self.failing.items():
            if subject[0] == "syntax":
                found.append(f"{subject[1]} cannot be used: {reason}")
        tests = self.facts.tests
        if tests and not tests["ok"] and not tests["stale"] and ("test",) in self.failing:
            count = f"{tests['failed']} failed" if tests["failed"] else "it did not pass"
            found.append(f"The last test run did not succeed ({count}): {tests['command'][:120]}")
        elif may_run and not self.declined and self.facts.unchecked and self.code and (self.lines >= 20 or len(self.code) > 1):
            names = ", ".join(PureWindowsPath(path).name for path in self.facts.unchecked[:6])
            found.append(f"Nothing ran after the last change to {names}. Run the tests or the program.")
        return found

    def state(self) -> str:
        tests = self.facts.tests
        if any(subject[0] in ("syntax", "test") for subject in self.failing):
            return "failed"
        if not self.code and not self.tested_files:
            return "none"
        if self.facts.unchecked:
            return "unchecked"
        return "own_tests" if tests and tests["ok"] and not tests["stale"] else "ran"

    def tests(self) -> TestCount | None:
        return TestCount(**self.facts.tests) if self.facts.tests else None
