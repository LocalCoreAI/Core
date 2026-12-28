"""Python execution and optional verification using the isolated guest."""
import ast
import re
from time import monotonic
from typing import Annotated
from uuid import uuid4

from pydantic import Field, StringConstraints

from . import sandbox
from .contracts import Contract, VerificationReport
from .environment import environment_limit, interactive, simulated_window, syntax_problem
from .tool_registry import Tool, ToolContext, ToolFailure, ToolLimits
from .verification import VerificationRegistry, candidate_digest
from .window_check import RUNNER, STAND_IN

Source = Annotated[str, StringConstraints(min_length=1, max_length=40000)]
Filename = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$")]
FileText = Annotated[str, StringConstraints(max_length=4000)]
RESERVED = {"candidate.py", "barnum_tests.py", "barnum_window.py"}


class PythonArguments(Contract):
    code: Source = Field(description="Executable source itself, up to 40000 characters. No Markdown.")
    tests: Source | None = Field(None, description="Separate Python test source importing candidate.")
    files: dict[Filename, FileText] = Field(default_factory=dict, max_length=4)
    artifacts: list[Filename] = Field(default_factory=list, max_length=3)


class PythonResult(sandbox.SandboxResult):
    verification: VerificationReport | None = None
    environment_limit: str | None = None


async def python_checks(candidate: str, tests: str | None, files: dict[str, str], minimum: int = 0) -> tuple[bool, str]:
    # Execute assertions, plain test_* functions and unittest.TestCase methods.
    marker = "barnum-tests-" + uuid4().hex
    runner = """import ast, pathlib, runpy, sys, types, unittest
sys.path.append(str(pathlib.Path.cwd()))
#WINDOW
# Virtual files are not visible to linecache through os.stat. Supply only
# workspace text so tracebacks show the exact failed assertion and source.
import linecache
for filename in ('candidate.py','barnum_tests.py'):
    source=pathlib.Path(filename).read_text(encoding='utf-8')
    linecache.cache[filename]=(len(source),None,source.splitlines(True),filename)
compile(pathlib.Path('candidate.py').read_text(encoding='utf-8'), 'candidate.py', 'exec')
"""
    if tests is None:
        runner += "import candidate as scope\ntree = ast.Module(body=[], type_ignores=[])\n"
    else:
        runner += """
path = pathlib.Path('barnum_tests.py')
tree = ast.parse(path.read_text(encoding='utf-8'))
scope = types.ModuleType('barnum_tests')
sys.modules[scope.__name__] = scope
scope.__file__=str(path)
exec(compile(tree,str(path),"exec"),vars(scope))
"""
    runner += """
suite = unittest.defaultTestLoader.loadTestsFromModule(scope)
plain = [fn for name, fn in vars(scope).items()
         if name.startswith('test_') and isinstance(fn, types.FunctionType)
         and fn.__module__ == scope.__name__]
if not (suite.countTestCases() or plain or any(isinstance(node, ast.Assert) for node in tree.body)):
    raise SystemExit('No top-level assertions, test_ functions, or unittest cases were found.')
for test in plain:
    import inspect
    if inspect.iscoroutinefunction(test) or inspect.isgeneratorfunction(test) or inspect.isasyncgenfunction(test):
        raise SystemExit('Use synchronous test functions or unittest.IsolatedAsyncioTestCase.')
    test()
passed = len(plain)
if suite.countTestCases():
    result = unittest.TextTestRunner().run(suite)
    passed += result.testsRun - len(result.skipped) - len(result.expectedFailures)
    if not result.wasSuccessful() or passed <= 0:
        raise SystemExit(1)
"""
    runner += f"""
if passed < {minimum}:
    raise SystemExit(f"Only {{passed}} tests passed. At least {minimum} were requested.")
print(f"{{passed}} tests passed")
print({marker!r})
"""
    extra = {}
    if simulated_window(candidate):
        runner = runner.replace("#WINDOW", "import barnum_window; barnum_window.install()")
        extra["barnum_window.py"] = STAND_IN
    result = await sandbox.run_python(
        {**files, **extra, "candidate.py": candidate, "barnum_tests.py": tests or "", "barnum_check.py": runner},
        "barnum_check.py", [],
    )
    if result.exit_code or not result.stdout.rstrip().endswith(marker):
        return False, (result.stderr or result.stdout[-1100:] or
                       "The test runner exited before completing the checks.")
    lines = result.stdout.rstrip().splitlines()
    count = lines[-2] if len(lines) > 1 else ""
    return True, (count + "." if re.fullmatch(r"[1-9]\d* tests passed", count)
                  else "The supplied test script exited successfully.")


async def window_check(candidate: str, files: dict[str, str]) -> tuple[bool | None, str]:
    """Run a tkinter program against a stand-in window. None means the check itself was inconclusive."""
    marker = "barnum-window-" + uuid4().hex
    result = await sandbox.run_python(
        {**files, "candidate.py": candidate, "barnum_window.py": STAND_IN,
         "barnum_check.py": RUNNER.replace("MARKER", repr(marker))}, "barnum_check.py", [],
    )
    last = (result.stdout.rstrip().splitlines() or [""])[-1].split()
    if len(last) != 3 or last[0] != marker:
        return None, "The simulated window check did not finish. Run the program on this PC to try it."
    if last[1] == "ok":
        return True, (f"Ran {last[2]} steps in a simulated window with simulated input, without errors. "
                      "Core cannot see how it looks or plays.")
    if last[1] == "program" and not environment_limit(result.stderr):
        return False, "The program failed in a simulated window.\n" + result.stderr[-1100:]
    return None, "The simulated window does not support everything this program uses. Run it on this PC to try it."


VERIFIERS = VerificationRegistry({"python_tests": python_checks})


SINGLE_CODE_REQUEST = re.compile(
    r"\b(?:return|output) (?:only )?(?:one|a single) python code block(?: with [^.\n]+)?\.?\s*"
    r"(?:if execution tools and tests are available, run the candidate before answering\.\s*)?\Z",
    re.I,
)
OPEN_FENCE = re.compile(r"^( {0,3})(\x60{3,}|~{3,})(.*)$")


def python_blocks(answer):
    """Consume whole fenced sections so other languages cannot leak into a candidate."""
    blocks = []
    lines = iter(answer.replace("\r\n", "\n").split("\n"))
    for line in lines:
        match = OPEN_FENCE.fullmatch(line)
        if not match:
            continue
        indent, fence, info = match.groups()
        language = info.strip().split(maxsplit=1)
        python = not language or language[0].casefold() in {"python","py","python3"}
        body = []
        for item in lines:
            close = item.lstrip(" ")
            if (len(item)-len(close) <= 3 and close.startswith(fence)
                    and not close.rstrip(" \t").strip(fence[0])):
                if python:
                    blocks.append("\n".join(body)+"\n")
                break
            if python:
                body.append(item[min(len(indent), len(item)-len(close)):])
        else:
            if python:
                return []
    return blocks


def answer_arguments(answer: str) -> dict | None:
    blocks = python_blocks(answer)
    if len(blocks) == 1 and 0 < len(blocks[0].strip()) <= 40000:
        return {"code": blocks[0].rstrip()}
    if (len(blocks) == 2 and all(0 < len(part.strip()) <= 40000 for part in blocks)
            and re.search(r"(?m)^(?:from candidate import|import candidate\b)", blocks[1])):
        return {"code": blocks[0].rstrip(), "tests": blocks[1].rstrip()}
    return None


def set_checked_answer(context: ToolContext):
    report = context.verification
    if (report and report.status == "verified" and report.candidate
            and not context.settings.system_prompt.strip() and SINGLE_CODE_REQUEST.search(context.request)
            and not re.search(r"^\x60{3}", report.candidate, re.M)):
        fence = chr(96) * 3
        context.checked_answer = f"{fence}python\n{report.candidate.rstrip()}\n{fence}"


async def verify_final_python(context: ToolContext, answer: str, files: dict[str, str]):
    blocks = python_blocks(answer)
    report = context.verification
    if not blocks or (len(blocks) == 1 and report and candidate_digest(blocks[0]) == report.candidate_sha256):
        return
    if context.state.get("ask_execution") or context.state.get("sandbox_denied"):
        # The reviewed call cannot authorize a different final implementation.
        context.verification = VerificationReport(
            status="untested", method="none", provenance="none", attempt=context.verification_attempts,
            candidate_sha256="", detail="The final code differs from the reviewed request. Submit it for fresh approval before testing.",
        )
        return
    if (len(blocks) == 1 and context.trusted_tests
            and context.verification_attempts < context.settings.agent.verification_attempts):
        await VERIFIERS.check("python_tests", context, blocks[0], None, files)
        set_checked_answer(context)
    elif report:
        report.status = "untested"
        report.detail = "The answer differs from the checked source. Its verification is unavailable."


def has_embedded_tests(source):
    # Parse only. The isolated guest retains responsibility for discovery and execution.
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError, OverflowError):
        return False
    for node in tree.body:
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            return True
        if isinstance(node,ast.ClassDef) and node.bases:
            if any(getattr(base,"attr",getattr(base,"id","")) in ("TestCase","IsolatedAsyncioTestCase")
                   for base in node.bases):
                return True
            if any(isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)) and fn.name.startswith("test") for fn in node.body):
                return True
    return False


def skip_reason(needs: str) -> str:
    return (f"This program needs {needs}, which the isolated checker does not have. "
            "Core did not run it. Its syntax is valid. Run it on this PC to try it.")


def precheck(arguments: dict, context: ToolContext) -> VerificationReport | None:
    """Settle answers that cannot be checked before asking for permission to run anything."""
    if context.trusted_tests:
        return None
    code = arguments["code"]
    if problem := syntax_problem(code):
        # Compiling finds this without running anything, so no approval is needed.
        return VerificationReport(
            status="failed", method="compile", provenance="none", attempt=context.verification_attempts,
            candidate_sha256=candidate_digest(code), candidate=code, detail=problem,
        )
    needs = interactive(code)
    if not needs or simulated_window(code) or (not needs[1] and (arguments.get("tests") or has_embedded_tests(code))):
        return None
    return VerificationReport(
        status="untested", method="unavailable", provenance="none", attempt=context.verification_attempts,
        candidate_sha256=candidate_digest(code), candidate=code, detail=skip_reason(needs[0]),
    )


MIN_TESTS = re.compile(r"\b(\d{1,4})\+?\s+(?:(?:meaningful|python|unit|unittest|distinct|different|automated)[ -]+)*(?:tests?|(?<=unittest )methods?)\b", re.I)
PROBE = re.compile(r"""(?:placeholder\s*=\s*True|pass|print\(\s*['"](?:hello(?:,? world)?!?|ready|test|ok)['"]\s*\))""", re.I)
WRITTEN_MODULE = re.compile(r"""(?:Path|open)\(\s*['"]([A-Za-z0-9][A-Za-z0-9_.-]{0,44}\.py)['"]\s*(?:,\s*['"]w[bt]?['"]|\)\.write_text\()""")


def remember_files(context: ToolContext, files: dict[str, str]):
    retained = {}
    remaining = 40000
    for name, value in reversed(list(files.items())):
        size = len(value.encode())
        if len(retained) < 8 and size <= remaining:
            retained[name] = value
            remaining -= size
    context.state["python_files"] = dict(reversed(list(retained.items())))


async def execute_python(arguments: PythonArguments, context: ToolContext) -> PythonResult:
    if RESERVED.intersection(arguments.files) or "barnum_check.py" in arguments.files:
        raise ToolFailure("invalid_arguments", "Choose workspace filenames other than Core's Python entry files.")
    code = arguments.code
    if not code.strip():
        raise ToolFailure("invalid_arguments", "Supply nonempty Python source in code.")
    if (not context.checking_answer and PROBE.fullmatch(code.strip()) and
            not re.search(r"\b(?:hello|placeholder|probe|smoke test|availability)\b", context.request, re.I)):
        raise ToolFailure("unnecessary_probe", "Python is already available. Submit the implementation directly in code.")
    files = context.state.get("python_files", {}) | arguments.files
    auto = context.settings.auto_verify
    targets = list(arguments.artifacts)
    # A writer can only return bounded, explicitly named files from the sandbox.
    written = [name for name in dict.fromkeys(WRITTEN_MODULE.findall(code))
               if name not in RESERVED and name != "barnum_check.py"]
    if auto:
        for name in arguments.artifacts:
            if name.endswith(".py") and name not in RESERVED and name != "barnum_check.py" and name not in written:
                written.append(name)
        targets = list(dict.fromkeys([*targets, *written]))[:3]
    candidate_call = bool(context.checking_answer or context.trusted_tests or arguments.tests or written or
                          re.search(r"(?m)^(?:class|def) ", code))
    if candidate_call:
        context.verification = None
        if not written:
            context.state["candidate"] = code
    if auto and arguments.tests and not context.trusted_tests:
        context.state["model_tests"] = arguments.tests
    model_tests = context.state.get("model_tests") if candidate_call else None

    async def verify_answer(answer: str):
        await verify_final_python(context, answer, files)
    if auto and candidate_call:
        context.verify_answer = verify_answer
    start = monotonic()

    async def run_candidate(source: str, outputs: list[str]) -> sandbox.SandboxResult:
        try:
            return await sandbox.run_python(files | {"candidate.py": source}, "candidate.py", outputs)
        except ToolFailure as error:
            if auto and candidate_call and context.verification_attempts < context.settings.agent.verification_attempts:
                context.verification_attempts += 1
                context.verification = VerificationReport(
                    status="untested", method="python_execution", provenance="none",
                    attempt=context.verification_attempts, candidate_sha256=candidate_digest(source),
                    candidate=source, detail=str(error), duration_ms=round((monotonic() - start) * 1000, 3),
                )
            raise

    # A program that needs a window or terminal is never started here. Its tests still can be.
    needs = None if context.trusted_tests or written else interactive(code)
    window = bool(needs) and auto and simulated_window(code)
    if needs and not window and (needs[1] or not (auto and (model_tests or has_embedded_tests(code)))):
        raise ToolFailure("unavailable_environment", skip_reason(needs[0]) +
                          " Keep the program and put testable logic in functions that import without it.")
    if needs:
        result = sandbox.SandboxResult(exit_code=0, stdout="", stderr="", truncated=False, artifacts={}, omitted_artifacts=[])
    else:
        result = await run_candidate(code, targets)
    limit = (environment_limit(result.stderr, context.request)
             if result.exit_code and auto and candidate_call and not context.trusted_tests else None)
    if result.exit_code == 0:
        artifacts = {name: value for name, value in result.artifacts.items()
                     if name not in RESERVED and name != "barnum_check.py"}
        files = {k: v for k, v in files.items() if k not in artifacts} | artifacts
        remember_files(context, files)
    verification = None
    if auto and context.verification_attempts < context.settings.agent.verification_attempts:
        candidate = code
        generated = [name for name in written if name in result.artifacts and not name.startswith("test_")]
        if written and len(generated) == 1 and result.exit_code == 0:
            candidate = result.artifacts[generated[0]]
            context.state["candidate"] = candidate
            if context.activity:
                context.activity("Executing generated module")
            model_tests = model_tests or next((result.artifacts[n] for n in written
                                               if n.startswith("test_") and n in result.artifacts), None)
            if model_tests:
                context.state["model_tests"] = model_tests
            checked = await run_candidate(candidate, [])
            limit = (environment_limit(checked.stderr, context.request)
                     if checked.exit_code and not context.trusted_tests else None)
            result = checked.model_copy(update={"artifacts": result.artifacts, "omitted_artifacts": result.omitted_artifacts})
        if written and candidate == code:
            context.verification = VerificationReport(
                status="untested", method="none", provenance="none", attempt=context.verification_attempts,
                candidate_sha256="", detail="File creation alone does not check the implementation. Submit its source directly.",
            )
            verification = context.verification
        elif context.trusted_tests or model_tests:
            if context.activity:
                context.activity("Retesting" if context.verification_attempts else "Running tests")
            verification = await VERIFIERS.check("python_tests", context, candidate, model_tests, files)
            if (verification and verification.status == "failed" and not context.trusted_tests and
                    (blocked := environment_limit(verification.detail, context.request))):
                limit = blocked
                verification.status = "untested"
                verification.detail = f"The tests need {blocked}, which the isolated checker does not have."
            elif limit:
                pass
            elif result.exit_code and verification and verification.status in ("verified", "partially_verified"):
                verification.status = "failed"
                verification.detail = "Tests passed but the script failed. " + (result.stderr[-800:] or str(result.exit_code))
            elif result.exit_code and verification and verification.status=="failed":
                verification.detail="Entry failed: "+result.stderr[-560:]+"\nTests: "+verification.detail[-1100:]
        elif context.checking_answer or window or candidate != code or has_embedded_tests(candidate):
            context.verification_attempts += 1
            minimum = MIN_TESTS.search(context.request)
            embedded = bool(has_embedded_tests(candidate))
            verification = VerificationReport(
                status="untested", method="python_tests" if embedded else "python_execution",
                provenance="model" if embedded else "none", attempt=context.verification_attempts,
                candidate_sha256=candidate_digest(candidate), candidate=candidate,
                detail="Execution started but did not complete.",
            )
            context.verification = verification
            try:
                if result.exit_code and not limit:
                    verification.status = "failed"
                    verification.detail = result.stderr or result.exception or f"Python exited with code {result.exit_code}."
                elif embedded:
                    if context.activity:
                        context.activity("Running embedded tests")
                    ok, verification.detail = await python_checks(candidate, None, files, int(minimum[1]) if minimum else 0)
                    blocked = None if ok else environment_limit(verification.detail, context.request)
                    if blocked:
                        limit = blocked
                        verification.status = "untested"
                        verification.detail = f"The tests need {blocked}, which the isolated checker does not have."
                    else:
                        verification.status = "partially_verified" if ok else "failed"
                elif window:
                    # Checked below against the stand-in window.
                    verification.method = "window_simulation"
                elif limit:
                    verification.detail = (f"The program needs {limit}, which the isolated checker does not have. "
                                           "Core could not check its behavior.")
                elif minimum:
                    verification.status = "failed"
                    verification.detail = f"Found no discoverable tests. Include at least {minimum[1]} test methods."
                else:
                    verification.status = "partially_verified"
                    verification.detail = "Script exited successfully. No separate test suite was run."
            except ToolFailure as error:
                verification.detail = str(error)
            finally:
                verification.duration_ms = round((monotonic() - start) * 1000, 3)
        elif context.state.get("candidate") == candidate:
            context.verification = verification = VerificationReport(
                status="untested", method="none", provenance="none", attempt=context.verification_attempts,
                candidate_sha256=candidate_digest(candidate), candidate=candidate,
                detail="Python executed. No tests ran for this implementation.",
            )
    elif auto and candidate_call:
        context.verification = verification = VerificationReport(
            status="untested", method="none", provenance="none", attempt=context.verification_attempts,
            candidate_sha256=candidate_digest(code), detail="The check limit was reached before testing this version.",
        )
    if window and verification and verification.status in ("partially_verified", "untested"):
        if context.activity:
            context.activity("Trying it in a simulated window")
        tested = verification.detail if verification.status == "partially_verified" else ""
        try:
            ok, detail = await window_check(code, files)
        except ToolFailure as error:
            ok, detail = None, str(error)
        if ok is not None:
            verification.status = "partially_verified" if ok else "failed"
        verification.detail = f"{tested} {detail}".strip()
        if not tested:
            verification.method = "window_simulation" if ok is not None else "unavailable"
        verification.duration_ms = round((monotonic() - start) * 1000, 3)
    elif verification and verification.status == "partially_verified" and (needs or limit):
        verification.detail += (f" The program itself needs {needs[0] if needs else limit} and was not checked here. "
                                "Run it on this PC to try it.")
    if needs and verification:
        # Report the test outcome. The program was never started.
        passed = verification.status != "failed"
        result = result.model_copy(update={"exit_code": 0 if passed else 1,
                                           "stdout" if passed else "stderr": verification.detail[-1800:]})
    set_checked_answer(context)
    return PythonResult(**result.model_dump(), environment_limit=needs[0] if needs else limit, verification=(
        verification.model_copy(update={"candidate": None}) if verification else None
    ))


PYTHON = Tool(
    "python", "Python sandbox",
    "Run isolated offline Python. Use standard library only, no GUI, native extensions or shell. Pass executable source directly as code, no probes or file-writing wrappers. "
    "Include test_* functions or unittest cases, or supply tests importing candidate. "
    "Only named text artifacts persist within this turn. Use observed failures to correct the source.",
    PythonArguments, PythonResult, execute_python,
    invalid_input="Provide code as one JSON string. Optional tests is a string, files a filename-to-text object, artifacts a filename array.",
    permission="sandbox_python",
    availability=sandbox.availability, accepts_attached_tests=True, answer_check=answer_arguments, answer_precheck=precheck, activity="Running Python",
    capabilities=frozenset({"programming", "simulation", "data_analysis", "optimization", "testing"}),
    hint=re.compile(r"\b(?:python|unit tests?|simulate|data analysis|debug(?:ging)?|run (?:this|the) code)\b", re.I),
    limits=ToolLimits(timeout=55, argument_bytes=80000, result_bytes=64000,
                      resources=("WASI default", "128 MiB guest memory", "18 seconds","in-memory files","no network")),
    show_inputs=False, input_summary=lambda args: {
        "code": args.code, "input_files": list(args.files), "requested_artifacts": args.artifacts,
    },
    success=lambda result: result.exit_code == 0 or bool(
        result.environment_limit and result.verification and result.verification.status != "failed"),
    feedback=lambda result: {
        "verification": ({"status": result.verification.status, "detail": result.verification.detail[-550:]}
                         if result.verification else None),
        "environment_limit": result.environment_limit,
        "program_exit_code": result.exit_code, "exception": result.exception,
        "stderr": result.stderr[-550:], "stdout": result.stdout[:400],
        "artifacts": list(result.artifacts), "truncated": result.truncated,
    },
)

