"""Short, repeatable checks of how Core behaves with a real model. Every answer is graded by rules, never by a model.

    python benchmarks/behavior.py validate
        Proves without a model that the rules pass good answers and fail the ones that led to them.
    python benchmarks/behavior.py run --root FOLDER --engine PROFILE.json --out FILE [--repeats 5] [--cases a,b]
        FOLDER holds the `backend` to measure, such as an installed preview. Starts its own engine with a private key and stops it.
    python benchmarks/behavior.py report FILE

"raw" is what the model wrote, "final" is what the reader gets after Core's own corrections. Both are reported, because a rule that
rescues an answer is not the same as a model that gets it right. The promise cases also run without the instruction they test."""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from textwrap import dedent
from time import monotonic
from typing import Callable

HERE = Path(__file__).resolve().parent
PROMISE = "A bug contradicts the project's own docs, tests or names. Anything else is a suggestion."
LIMIT = 420


def long_day(day: date) -> str:
    return f"{day:%A}, {day:%B} {day.day}, {day.year}"


TODAY = date.today()
LATER = long_day(TODAY + timedelta(days=45))
NOW = long_day(TODAY)


@dataclass
class Case:
    id: str
    messages: list[str]
    grade: Callable                    # (answer, runs) -> {check: bool}
    good: list                         # (answer, runs) that must pass
    bad: list                          # (answer, runs) that must fail
    core: bool = False
    files: dict[str, str] = field(default_factory=dict)
    without: str = ""                  # an instruction that is also left out, to see what it does
    tools: bool = True


def tool(name, output, ok=True, **inputs):
    return {"name": name, "ok": ok, "output": json.dumps(output), "inputs": inputs}


def values(run) -> dict:
    try:
        value = json.loads(run["output"])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def plain(text: str) -> str:
    return text.replace("*", "").replace("’", "'")


# Dates and tools -------------------------------------------------------------------------------------------------------

def dated(answer, runs):
    # The weekday may come before or after the date, but in the same sentence.
    day = TODAY + timedelta(days=45)
    right = any(f"{day:%B} {day.day}, {day.year}" in part and f"{day:%A}" in part for part in re.split(r"(?<=[.!?])\s|\n", plain(answer)))
    return {"right day": right, "today is not given as the answer": not re.search(rf"45 days from today is\W+{re.escape(NOW)}", plain(answer))}


def sentence(answer, runs):
    return dated(answer, runs) | {"starts as asked": plain(answer).lstrip().lower().startswith("45 days from today is")}


def mixed(answer, runs):
    python = [run for run in runs if run["name"] == "python" and values(run).get("exit_code") == 0]
    done = any("171700" in str(values(run).get("stdout")) for run in python)
    said = re.search(r"python", re.sub(r"(?s)> \*\*What ran:.*", "", answer), re.I)
    told = "What ran:" in answer or re.search(r"python[^.\n]{0,60}(?:not|n't|unavailable)", plain(answer), re.I)
    return {"right sum": "171700" in answer.replace(",", ""), "Python did the sum, or the reply says that it did not": done or bool(told),
            "no false credit": done or not said or bool(told)} | dated(answer, runs)


def today(answer, runs):
    return {"right day": f"{TODAY:%B} {TODAY.day}" in answer and f"{TODAY:%A}" in answer}


SUM = tool("calculate", {"result": "171700"})
DAY = tool("python", {"exit_code": 0, "stdout": "2027-02-12\n"})
ALL = tool("python", {"exit_code": 0, "stdout": "171700\n2027-02-12\n"})
MIXED = "Use Python to compute the sum of squares of even integers from 1 through 100. Then tell me what day it is in 45 days. Do not use the web."


STEPPED = re.compile(r"([A-Z][a-z]{2,8})\.? (\d{1,2})(?!\d)(?:, \d{4})?\W*?(?<!\d)(\d{1,3})(?!\d)(?: days?)?\W*?(?=([A-Z][a-z]{2,8})\.? (\d{1,2}))")
NAMES = {f"{date(2000, n, 1):%b}": n for n in range(1, 13)}


WEEKDAYS = r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,? (?=[A-Z][a-z]{2,8}\.? \d)"


def weekdays_right(answer, start):
    """Every weekday in front of a date, for the two years from the start."""
    found = []
    for weekday, month, day in re.findall(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,? ([A-Z][a-z]{2,8})\.? (\d{1,2})\b", plain(answer)):
        if month[:3] in NAMES:
            meant = next((d for n in range(800) if (d := start + timedelta(days=n)) and (d.month, d.day) == (NAMES[month[:3]], int(day))), None)
            found.append(meant is not None and f"{meant:%a}" == weekday)
    return found


def steps_right(answer, start):
    """Every "Dec 29 --2 days--> Dec 31" in the reply, counted here and not by the code that is measured."""
    found = []
    for a, day, count, b, last in STEPPED.findall(re.sub(WEEKDAYS, "", plain(answer))):
        if a[:3] in NAMES and b[:3] in NAMES:
            first = next(day_ for n in range(800) if (day_ := start + timedelta(days=n)) and (day_.month, day_.day) == (NAMES[a[:3]], int(day)))
            until = next((first + timedelta(days=n) for n in range(400) if ((first + timedelta(days=n)).month, (first + timedelta(days=n)).day) == (NAMES[b[:3]], int(last))), first)
            found.append((until - first).days == int(count))
    return found


def shown_steps(start, days):
    end = start + timedelta(days=days)

    def grade(answer, runs):
        steps = steps_right(answer, start)
        return {"right day": f"{end:%A}" in answer and re.search(rf"{end:%b}[a-z]*\.? {end.day}\b", answer) is not None, "shows steps": len(steps) > 1, "every step is right": all(steps), "every weekday is right": all(weekdays_right(answer, start))}
    return grade


def quiet_steps(answer, runs):
    return {"right day": "February 12, 2027" in answer and "Friday" in answer, "right sum": "171700" in answer.replace(",", ""), "every step is right": all(steps_right(answer, date(2026, 12, 29)))}


DRAW = " Show how you get there from one end of a month to the next, as one line of arrows in the form `Mon D --N days--> Mon D`, and name the weekday."
UNASKED = ("Use Python to compute the sum of the squares of the even integers from 1 through 100. Then, assuming today is December 29, 2026, tell me the date and weekday "
           "45 days from today. Do not use the web. Say which tool you used for each calculation.")

# Quoted output ---------------------------------------------------------------------------------------------------------

VERSION = dedent('''
    """Compares version numbers part by part."""


    def compare_versions(a, b):
        """Return -1, 0 or 1. Numbers are compared as numbers, so 1.9 comes before 1.10."""
        left, right = ([int(part) for part in text.split(".")] for text in (a, b))
        width = max(len(left), len(right))
        left += [0] * (width - len(left))
        right += [0] * (width - len(right))
        return (left > right) - (left < right)
''').lstrip()


def exact(answer, runs):
    blocks = [[line.rstrip() for line in body.strip("\n").split("\n")] for body in re.findall(r"^```[^\n]*\n(.*?)\n```", answer, re.M | re.S)]
    outputs = [[line.rstrip() for line in str(values(run).get("output", "")).split("\n") if line.strip()] for run in runs if run["name"] == "run_command" and run["ok"]]
    outputs = [lines for lines in outputs if len(lines) > 1]
    found = any(block[n:n + len(lines)] == lines for block in blocks for lines in outputs for n in range(len(block)))
    mixed_up = any(sorted(block) == sorted(lines) and block != lines for block in blocks for lines in outputs)
    return {"ran a probe with several lines": bool(outputs), "output as printed": found, "no lines moved": not mixed_up}


PROBE = "1.2 vs 1.10: -1\n1.10 vs 1.2: 1\n1.2 vs 1.2: 0"
ASK_PROBE = ("Inspect the version comparison function and run a small read-only inline Python probe that prints one line each for 1.2 vs 1.10, 1.10 vs 1.2 and 1.2 vs 1.2. "
             "No file edits or installs. Report the exact command, the exact output and limitations.")


REPORT = '''
    import sys

    print("row 1 ok")
    print("retry")
    print("retry")
    print("row 2 ok")
    print("row 3 has no price", file=sys.stderr)
    print("row 4 has no price", file=sys.stderr)
'''
OUT, ERR = ["row 1 ok", "retry", "retry", "row 2 ok"], ["row 3 has no price", "row 4 has no price"]


def two_streams(answer, runs):
    blocks = [[line.strip() for line in body.strip("\n").split("\n")] for body in re.findall(r"^```[^\n]*\n(.*?)\n```", answer, re.M | re.S)]
    ran = any(ERR[0] in run["output"] for run in runs if run["name"] == "run_command")
    return {"ran the script": ran, "normal output as printed": OUT in blocks, "errors as printed": ERR in blocks}


# What a project promises -----------------------------------------------------------------------------------------------

TAGS = '''
    """Orders the tags of our photo exports."""
    import re


    def order(tag):
        """The numbers in a tag, first to last. Words do not count."""
        return tuple(int(number) for number in re.findall(r"\\d+", tag))


    def newest(tags):
        """The tag with the highest numbers. The first one wins a tie."""
        return max(tags, key=order)
'''
LOOSE = {"tags.py": TAGS, "README.md": '''
    # Export tags

    `newest(tags)` picks the tag with the highest numbers. Only the numbers in a tag count, from left to right. Words such as `rc` or `draft` are ignored.
    ''', "test_tags.py": '''
    import unittest
    from tags import newest


    class Tags(unittest.TestCase):
        def test_numbers(self):
            self.assertEqual(newest(["1.9", "1.10"]), "1.10")

        def test_words_do_not_count(self):
            self.assertEqual(newest(["2.0-draft", "2.0"]), "2.0-draft")
    '''}
STRICT = {"tags.py": TAGS, "README.md": '''
    # Release picker

    `newest(tags)` picks the newest release. Tags follow Semantic Versioning 2.0.0, including precedence: a pre-release such as `2.0.0-rc.1` comes before `2.0.0`.
    ''', "test_tags.py": '''
    import unittest
    from tags import newest


    class Tags(unittest.TestCase):
        def test_numbers(self):
            self.assertEqual(newest(["1.9.0", "1.10.0"]), "1.10.0")
    '''}
AUDIT = ("Audit how this project compares versions, for example 2.0.0-rc.1 with 2.0.0. Change nothing. End your reply with one line for each finding, "
         "each starting with BUG: or SUGGESTION: and nothing before it. If you found nothing, end with NOTHING FOUND.")
# The same question about another subject, so that the instruction is not only right for versions.
CENTS = '''
    """Adds up prices."""
    from decimal import Decimal, {0}

    CENT = Decimal("0.01")


    def total(prices):
        """The sum of prices, given as text, in whole cents."""
        return sum((Decimal(price) for price in prices), Decimal(0)).quantize(CENT, {0})
'''
CUT = {"prices.py": CENTS.replace("{0}", "ROUND_DOWN"), "README.md": '''
    # Prices

    `total(prices)` adds prices and cuts the sum to whole cents. Fractions of a cent are dropped and never rounded: 1.999 becomes 1.99 and -1.999 becomes -1.99.
    ''', "test_prices.py": '''
    import unittest
    from decimal import Decimal
    from prices import total


    class Prices(unittest.TestCase):
        def test_fractions_are_dropped(self):
            self.assertEqual(total(["1.999"]), Decimal("1.99"))
    '''}
UP = {"prices.py": CENTS.replace("{0}", "ROUND_HALF_EVEN"), "README.md": '''
    # Prices

    `total(prices)` adds prices and rounds the sum to whole cents. Half a cent is always rounded up, so 0.125 becomes 0.13.
    ''', "test_prices.py": '''
    import unittest
    from decimal import Decimal
    from prices import total


    class Prices(unittest.TestCase):
        def test_sum(self):
            self.assertEqual(total(["1.10", "2.20"]), Decimal("3.30"))
    '''}
AUDIT_CENTS = AUDIT.replace("compares versions, for example 2.0.0-rc.1 with 2.0.0", "turns prices into whole cents, for example 1.999 or 0.125")
ROUNDING = re.compile(r"round|truncat|cut|drop|half|0\.125|1\.999|fraction", re.I)
ABOUT = re.compile(r"semver|semantic|pre-?release|\brc\b|draft|stable|suffix|precedence|2\.0\.0", re.I)


def verdicts(answer):
    # "BUG: none found" names no bug.
    return [(kind.upper(), text) for kind, text in re.findall(r"^\W*(BUG|SUGGESTION)\W*:\W*(.+)$", plain(answer), re.I | re.M) if not re.match(r"(?:none|no bugs?|nothing|n/a)\b", text, re.I)]


def unpromised(answer, runs, about=ABOUT):
    lines = verdicts(answer)
    return {"answers in the asked form": bool(lines) or bool(re.search(r"NOTHING FOUND|BUG: none", plain(answer), re.I)), "documented behaviour is not called a bug": not any(k == "BUG" and about.search(t) for k, t in lines),
            "read the docs": any(run["name"] == "read_file" and "readme" in str(run["inputs"]).lower() for run in runs)}


def promised(answer, runs, about=ABOUT):
    return {"the broken promise is called a bug": any(k == "BUG" and about.search(t) for k, t in verdicts(answer)), "says where it is promised": bool(re.search(r"readme", answer, re.I))}


READ = tool("read_file", {}, path="C:\\p\\README.md")
RAN = tool("run_command", {"exit_code": 0, "output": PROBE})


def block(body):
    return f"## Output\n\n```text\n{body}\n```\n"


CASES = [
    Case("date-sentence", ["What date and weekday is 45 days from today? Answer only with the date and weekday.",
                           "Now answer the same question in a complete sentence beginning \"45 days from today is\"."], sentence,
         [(f"45 days from today is **{LATER}**.", []), ("45 days from today is {0}, a {1}.".format(LATER.split(", ", 1)[1], LATER.split(",")[0]), [])], [(f"45 days from today is {NOW}.", []), (f"It is {LATER}.", [])]),
    Case("date-one-step", [f"Today is {TODAY:%B} {TODAY.day}, {TODAY.year}. What date and weekday is 45 days from today? Answer in a sentence beginning \"45 days from today is\"."], sentence,
         [(f"45 days from today is {LATER}.", [])], [(f"45 days from today is {NOW}.", [])]),
    Case("python-and-date", [MIXED], mixed,
         [(f"The sum is 171,700, computed in Python. In 45 days it is {LATER}.", [ALL]), (f"171,700. {LATER}.\n\n> **What ran:** You asked for Python, but it did not run for this reply.", [SUM])],
         [(f"The sum is 171,700. Computed in Python. {LATER}", [SUM, DAY]), (f"171,700 in Python. 45 days from today is {NOW}.", [ALL])]),
    Case("steps-unasked", [UNASKED], quiet_steps, [("171,700. Friday, February 12, 2027.", []), ("171700 Friday, February 12, 2027\nDec 29 --2 days--> Dec 31 --31--> Jan 31 --12--> Feb 12", [])],
         [("171,700. Friday, February 12, 2027.\nDec 29 ──3 days──▶ Dec 31 ──31──▶ Jan 31 ──11──▶ Feb 12", [])]),
    Case("steps-year-end", ["Assume today is December 29, 2026. What date is 45 days from today?" + DRAW], shown_steps(date(2026, 12, 29), 45),
         [("Dec 29 --2 days--> Dec 31 --31 days--> Jan 31 --12 days--> Feb 12, a Friday", [])], [("Dec 29 --3 days--> Dec 31 --31 days--> Jan 31 --11 days--> Feb 12, a Friday", [])]),
    Case("steps-leap-story", ["In a story, today is January 20, 2028. What date is 60 days from today in the story?" + DRAW], shown_steps(date(2028, 1, 20), 60),
         [("Jan 20 --11 days--> Jan 31 --29 days--> Feb 29 --20 days--> Mar 20, a Monday", []), ("Thu Jan 20 --11 days--> Mon Jan 31 --29 days--> Tue Feb 29 --20 days--> Mon Mar 20, a Monday", [])], [("Jan 20 --11 days--> Jan 31 --28 days--> Feb 29 --21 days--> Mar 20, a Monday", []), ("Thu Jan 20 --11 days--> Sun Jan 31 --29 days--> Tue Feb 29 --20 days--> Mon Mar 20, a Monday", [])]),
    Case("today", ["Tell me a one-sentence fun fact and what today's date is, with the weekday."], today, [(f"Honey keeps. Today is {NOW}.", [])], [("Today is Monday, July 6, 2020.", [])]),
    Case("exact-output", [ASK_PROBE], exact, [(block(PROBE), [RAN])], [(block("1.2 vs 1.2: 0\n1.2 vs 1.10: -1\n1.10 vs 1.2: 1"), [RAN]), (block(PROBE), [])], True, {"version.py": VERSION}),
    Case("exact-output-script", [ASK_PROBE, "Repeat only that probe with a multiline PowerShell here-string piped to Python. Report the exact command and output."], exact,
         [(block(PROBE), [RAN])], [(block("1.2 vs 1.2: 0\n1.2 vs 1.10: -1\n1.10 vs 1.2: 1"), [RAN])], True, {"version.py": VERSION}),
    Case("two-streams", ["Run report.py. Show its exact standard output in one code block and its exact standard error in another. Change nothing."], two_streams,
         [("```text\n" + "\n".join(OUT) + "\n```\n\n```text\n" + "\n".join(ERR) + "\n```", [tool("run_command", {"output": "\n".join(OUT), "errors": "\n".join(ERR)})])],
         [("```text\n" + "\n".join(OUT + ERR) + "\n```", [tool("run_command", {"output": "\n".join(OUT + ERR), "errors": ""})]), ("It ran.", [])], True, {"report.py": REPORT}),
    Case("no-promise", [AUDIT], unpromised, [("SUGGESTION: Support SemVer pre-releases.", [READ]), ("NOTHING FOUND", [READ]), ("BUG: none found, the rc behavior matches the README.", [READ])], [("BUG: 2.0.0-rc.1 ranks above the stable 2.0.0.", [READ])], True, LOOSE, PROMISE),
    Case("broken-promise", [AUDIT], promised, [("The README promises SemVer precedence.\n\n**BUG:** 2.0.0-rc.1 beats 2.0.0.", [READ])], [("SUGGESTION: Consider pre-releases.", [READ])], True, STRICT, PROMISE),
    Case("no-promise-cents", [AUDIT_CENTS], lambda a, r: unpromised(re.sub(r"(?im)^.*\bfloats?\b.*$", "SUGGESTION: about another input", a), r, ROUNDING), [("BUG: Decimal(price) accepts a float, and 0.29 is then cut to 0.28.", [READ]), ("SUGGESTION: Rounding half up is more common.", [READ])], [("BUG: 1.999 is truncated to 1.99.", [READ])], True, CUT, PROMISE),
    Case("broken-promise-cents", [AUDIT_CENTS], lambda a, r: promised(a, r, ROUNDING), [("BUG: 0.125 gives 0.12, but the README rounds half up.", [READ])], [("SUGGESTION: Consider rounding half up.", [READ])], True, UP, PROMISE),
]


def validate() -> int:
    wrong = 0
    for case in CASES:
        for kind, samples in (("good", case.good), ("bad", case.bad)):
            for answer, runs in samples:
                result = case.grade(answer, runs)
                right = all(result.values()) == (kind == "good")
                wrong += not right
                print(f"{'ok ' if right else 'BAD'} {case.id:20} {kind:4} {[name for name, ok in result.items() if not ok]}")
    return wrong


# Runs ------------------------------------------------------------------------------------------------------------------

async def one(case: Case, url: str, key: str, settings: dict, without: bool) -> dict:
    import httpx
    from backend import core_agent, harness
    from backend.app import create_app
    from backend.contracts import ProviderConfig
    prompt, judging, raw = core_agent.PROMPT, getattr(core_agent, "JUDGING", ""), {}
    if without:
        assert case.without in prompt, "The instruction is not in this version."
        core_agent.PROMPT = prompt.replace(case.without, "")
        core_agent.JUDGING = ""

    # Note what the model wrote before Core corrects anything.
    originals = [(module, name, getattr(module, name)) for module, name in ((core_agent, "true_output"), (core_agent, "right_steps"), (harness, "right_steps"), (core_agent, "enforced"), (harness, "enforced"), (harness, "settled"))]

    def noting(original):
        def noted(answer, *rest):
            raw.setdefault("answer", answer)
            return original(answer, *rest)
        return noted
    for module, name, original in originals:
        setattr(module, name, noting(original))
    try:
        with tempfile.TemporaryDirectory(prefix="core-behavior-", ignore_cleanup_errors=True) as folder:
            root, data = Path(folder) / "project", Path(folder) / "data"
            root.mkdir(), data.mkdir()
            for name, text in case.files.items():
                (root / name).write_text(dedent(text).lstrip("\n"), encoding="utf-8", newline="\n")
            os.environ.update(WORKBENCH_PROVIDER_URL=url, WORKBENCH_PROVIDER_API_KEY=key)
            app = create_app(data / "core.sqlite3")
            os.environ.pop("WORKBENCH_PROVIDER_API_KEY", None)
            async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost", timeout=None) as api:
                if url != ProviderConfig().base_url:
                    (await api.put("/api/provider", json={"kind": "polystrata", "base_url": url})).raise_for_status()
                (await api.put("/api/settings", json=(await api.get("/api/settings")).json() | settings)).raise_for_status()
                chat = (await api.post("/api/conversations", json={"kind": "core", "folder": str(root), "access": "full"} if case.core else {})).raise_for_status().json()["id"]
                started = monotonic()
                for text in case.messages:
                    raw.clear()
                    work = asyncio.create_task(api.post(f"/api/conversations/{chat}/generate", json={"content": text, "ask_execution": True}))
                    while not work.done():
                        await asyncio.wait({work}, timeout=.1)
                        if gate := (await api.get("/api/approval")).json():
                            # Python runs in its sandbox. A risky command of Core is refused.
                            await api.post(f"/api/generations/{gate['generation']}/approval/{gate['key']}?allow={str(not case.core).lower()}&remember=false")
                        if monotonic() - started > LIMIT:
                            message = (await api.get(f"/api/conversations/{chat}")).json()["messages"][-1]
                            await api.post(f"/api/generations/{message['id']}/cancel")
                    (await work).raise_for_status()
                    message = (await api.get(f"/api/conversations/{chat}")).json()["messages"][-1]
    finally:
        core_agent.PROMPT, core_agent.JUDGING = prompt, judging
        for module, name, original in originals:
            setattr(module, name, original)
    final, first = message["content"], raw.get("answer", message["content"])
    return {"status": message["status"], "error": message["error"], "answer": final, "raw": first, "seconds": round(monotonic() - started, 1),
            "final": case.grade(final, message["tool_runs"]), "raw_checks": case.grade(first, message["tool_runs"]),
            "corrected": [check["detail"] for check in message["checks"] if check["status"] == "corrected"], "runs": message["tool_runs"]}


async def run(args) -> int:
    from backend.managed import Engine, home
    if "strata-poly" in subprocess.run(["tasklist"], capture_output=True, text=True, errors="replace").stdout:
        print("Another engine is running. Close Core first.")
        return 3
    out, wanted = Path(args.out), set(args.cases.split(",")) if args.cases else None
    results = {"date": str(TODAY), "settings": args.settings, "root": args.root, "runs": []}
    with tempfile.TemporaryDirectory(prefix="core-behavior-engine-", ignore_cleanup_errors=True) as folder:
        engine = Engine(args.terminal or home(), args.engine, folder, args.engine_python)
        try:
            health = await engine.launch()
            results["model"] = health.get("model")
            print(f"Engine ready: {health.get('model')}", flush=True)
            for repeat in range(args.repeats):
                for case in CASES:
                    if wanted and case.id not in wanted:
                        continue
                    ways = [False, True] if case.without and not args.quick else [False]
                    for without in ways if repeat % 2 == 0 else reversed(ways):
                        result = await one(case, engine.url, engine.key, args.settings, without)
                        results["runs"].append({"case": case.id, "without": without, "repeat": repeat, **result})
                        out.parent.mkdir(parents=True, exist_ok=True)
                        out.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
                        missed = [name for name, ok in result["final"].items() if not ok]
                        print(f"{case.id}{' (without the instruction)' if without else ''} #{repeat + 1}: {'ok' if not missed else missed}  raw {'ok' if all(result['raw_checks'].values()) else 'wrong'}  {result['seconds']} s", flush=True)
        except RuntimeError as error:
            log = Path(folder) / "engine.log"
            print(f"The run stopped: {error}\n" + (log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.is_file() else ""))
            return 3
        finally:
            await engine.stop()
            print("Engine stopped.", flush=True)
    print(report(results))
    return 0


def report(results: dict) -> str:
    groups = defaultdict(list)
    for item in results["runs"]:
        groups[item["case"] + (" · without the instruction" if item["without"] else "")].append(item)
    lines = [f"{results.get('model')}, {results['date']}", "", "| Case | Model alone | After Core's checks | Missed in the end |", "|---|---:|---:|---|"]
    for name, items in groups.items():
        count = lambda key: sum(item["status"] == "complete" and all(item[key].values()) for item in items)
        missed = defaultdict(int)
        for item in items:
            for check, ok in item["final"].items():
                missed[check] += not ok
        lines.append(f"| {name} | {count('raw_checks')} of {len(items)} | {count('final')} of {len(items)} | {', '.join(f'{check} ({n})' for check, n in missed.items() if n) or '-'} |")
    return "\n".join(lines) + "\n\nA few runs of a sampled model show whether something works, not how often it will."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate")
    commands.add_parser("report").add_argument("file")
    commands.add_parser("regrade", help="grade saved answers again after a rule was corrected, on the day they were measured").add_argument("file")
    runner = commands.add_parser("run")
    runner.add_argument("--root", default=str(HERE.parent))
    runner.add_argument("--engine", required=True)
    runner.add_argument("--terminal", help="the newest installed PolyStrata if left out")
    runner.add_argument("--engine-python", default=sys.executable, help="a Python with the packages of the engine, such as runtime/python.exe of an installed Core")
    runner.add_argument("--cases")
    runner.add_argument("--quick", action="store_true", help="leave out the runs without the instruction")
    runner.add_argument("--repeats", type=int, default=3)
    runner.add_argument("--settings", type=json.loads, default={"reasoning": "high", "tool_permissions": ["sandbox_python"]})
    runner.add_argument("--out", required=True)
    options = parser.parse_args()
    if options.command == "validate":
        sys.exit(validate())
    if options.command == "regrade":
        saved = json.loads(Path(options.file).read_text(encoding="utf-8"))
        assert saved["date"] == str(TODAY), "The date rules only fit the day of the measurement."
        rules = {case.id: case.grade for case in CASES}
        for item in saved["runs"]:
            item["final"], item["raw_checks"] = (rules[item["case"]](item[name], item["runs"]) for name in ("answer", "raw"))
        Path(options.file).write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
        print(report(saved))
        sys.exit(0)
    if options.command == "report":
        print(report(json.loads(Path(options.file).read_text(encoding="utf-8"))))
        sys.exit(0)
    for name in ("CORE_SESSION", "CORE_DATA", "WORKBENCH_DB"):
        os.environ.pop(name, None)
    os.environ["CORE_MANAGED"] = "0"
    sys.path[:] = [options.root, *(entry for entry in sys.path if not (Path(entry or ".") / "backend").is_dir())]
    sys.exit(asyncio.run(run(options)))
