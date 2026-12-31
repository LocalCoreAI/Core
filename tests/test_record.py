"""A reply must not name the wrong tool or retype output in another order. The first cases are the replies from the preview recheck."""
import asyncio
import json
from types import SimpleNamespace as NS
import sys
from datetime import date

import pytest

from backend.contracts import Settings, ToolRun
from backend.record import settled, true_output, wrong_tools
from backend.tool_routing import asks_for_python
from test_agent import call, completed
from test_core_agent import Chat, app, context, place, run, script, use, windows  # noqa: F401
from test_review_fixes import registry_with_python

PROBE = "1.2 vs 1.10: -1\n1.10 vs 1.2: 1\n1.2 vs 1.2: 0"
ASKED = "Run a small read-only inline Python probe. Report the exact command, output and limitations."
MIXED = "Use Python to compute the sum of squares of even integers from 1 through 100. Then tell me what day it is in 45 days. Do not use the web."


def ran(name, output, ok=True, **inputs):
    return ToolRun(name=name, ok=ok, status="succeeded" if ok else "failed", duration_ms=1, inputs=inputs, output=json.dumps(output))


def shell(output, errors="", code=0):
    return ran("run_command", {"exit_code": code, "output": output, "errors": errors}, code == 0, command="python probe.py")


SUM = ran("calculate", {"result": "171700"}, expression="sum(n**2 for n in range(2, 101, 2))")
DAY = ran("python", {"exit_code": 0, "stdout": "2027-02-12\n", "stderr": ""}, code="print(datetime.date(2026,12,29) + datetime.timedelta(days=45))")
BOTH = ran("python", {"exit_code": 0, "stdout": "171700\n2027-02-12\n", "stderr": ""}, code="print(sum(n**2 for n in range(2, 101, 2)))")


def test_the_sum_from_the_calculator_is_not_credited_to_python():
    answer = "**The sum of squares of even integers from 1 to 100 is 171,700.** Computed in Python as `sum(n**2 for n in range(2, 101, 2))`.\n\n**45 days from today is Friday, February 12, 2027.**"
    text, changes = settled(answer, MIXED, [SUM, DAY], True)
    assert text.startswith(answer) and text.endswith("> **What ran:** The calculator worked out 171,700, not Python.") and changes
    assert settled(answer, MIXED, [BOTH], True) == (answer, [])


@pytest.mark.parametrize(("answer", "runs", "said"), [
    ("I ran this in Python and got 171,700.", [SUM], "Python did not run for this reply. The calculator worked out 171,700."),
    ("I used Python to check it.", [], "Python did not run for this reply."),
    ("Python returned 171700.", [SUM], "Python did not run for this reply. The calculator worked out 171,700."),
    ("The result, computed with the calculator, is 171,700.", [BOTH], "The calculator did not run for this reply. Python worked out 171,700."),
])
def test_a_tool_that_did_not_do_the_work_is_named(answer, runs, said):
    assert wrong_tools(answer, runs) == said


@pytest.mark.parametrize(("answer", "runs"), [
    ("Computed in Python: 171,700.", [BOTH]), ("The calculator gave 171,700.", [SUM]), ("You can compute this in Python with `sum()`.", [SUM]),
    ("I did not use Python for this.", [SUM]), ("Earlier I ran this in Python.", [SUM]), ("I used the calculator for 171,700 and Python for the date.", [SUM, DAY]),
    ("The mean is computed in Python with `statistics.mean`.", []), ("Python's sorted() is stable.", [SUM]), ("```\nI ran this in Python\n```", []),
])
def test_true_or_general_statements_stay(answer, runs):
    assert wrong_tools(answer, runs) == ""


def test_a_passed_over_request_for_python_is_disclosed():
    assert wrong_tools("The sum is 171,700.", [SUM], True) == "You asked for Python, but it did not run for this reply. The calculator did the arithmetic."
    assert "Turn on code." in wrong_tools("It is 5.", [], True, "Turn on code.")
    assert not wrong_tools("Python is not available here, so I used the calculator: 171,700.", [SUM], True)
    failed = ran("python", {"exit_code": 1, "stdout": "", "stderr": "NameError"}, False, code="x")
    assert not wrong_tools("The code failed with a NameError.", [failed], True)


@pytest.mark.parametrize(("text", "expected"), [
    (MIXED, True), ("Calculate 2**50 with Python", True), ("How do I use Python to add numbers?", False), ("Add these without Python", False),
    ("Write a Python function that adds numbers", False), ("What is 2+2?", False),
])
def test_what_counts_as_asking_for_python(text, expected):
    assert asks_for_python(text) is expected


def test_only_python_is_offered_when_it_was_named():
    from backend.tool_routing import select_tools

    def names(text, ready=True):
        settings = Settings(verification="auto", tool_permissions=("sandbox_python",))
        return {tool.name for tool in asyncio.run(select_tools(text, "default", settings, (), True, registry=registry_with_python(ready), basics=True)).offered}
    assert "python" in names(MIXED) and "calculate" not in names(MIXED)
    assert "calculate" in names(MIXED, ready=False) and "python" not in names(MIXED, ready=False)
    assert "calculate" in names("What is 17% of 2,340?")


# Quoted output ---------------------------------------------------------------------------------------------------------

def quoted(body, label="## Output", lang="text"):
    return f"{label}\n\n```{lang}\n{body}\n```\n\nDone."


def test_reordered_output_gets_its_order_back():
    text, changes = true_output(quoted("1.2 vs 1.2: 0\n1.2 vs 1.10: -1\n1.10 vs 1.2: 1"), ASKED, [shell(PROBE)])
    assert text == quoted(PROBE) and len(changes) == 1
    assert true_output(text, ASKED, [shell(PROBE)]) == (text, [])


@pytest.mark.parametrize(("body", "label", "asked", "runs"), [
    (PROBE, "## Output", ASKED, [shell(PROBE)]),
    ("1.10 vs 1.2: 1\n1.2 vs 1.2: 0", "The last lines of the output:", ASKED, [shell(PROBE)]),
    ("1.2 vs 1.10: -1\n…\n1.2 vs 1.2: 0", "Exact output:", ASKED, [shell(PROBE)]),
    ("1.2 vs 1.2: 0\n1.2 vs 1.10: -1\n1.10 vs 1.2: 1", "Output, sorted by result:", "Run it", [shell(PROBE)]),
    ("1.2 vs 1.2: 0\n1.2 vs 1.10: -1\n1.10 vs 1.2: 1", "Output", "Run it and sort the output alphabetically", [shell(PROBE)]),
    ("b\na\nc", "The files", "Which files?", [shell("a\nb\nc")]),
    ("PS C:\\x> python probe.py\n" + PROBE + "\nExit code: 0", "Exact output", ASKED, [shell(PROBE)]),
    ("a\nb", "Output", ASKED, [shell("b\na"), shell("a\nb")]),
    ("Traceback\nboom", "Exact output of the error stream", ASKED, [shell("fine", "Traceback\nboom", 1)]),
    ("fine\nTraceback\nboom", "Exact output", ASKED, [shell("fine", "Traceback\nboom", 1)]),
    ("total 5", "Output", "What does it print?", [shell("total 4")]),
])
def test_faithful_or_openly_changed_output_stays(body, label, asked, runs):
    assert true_output(quoted(body, label), asked, runs) == (quoted(body, label), [])


def test_changed_lines_are_restored_only_when_exact_output_is_claimed():
    body = "1.2 vs 1.10: less\n1.10 vs 1.2: 1\n1.2 vs 1.2: 0"
    assert true_output(quoted(body), ASKED, [shell(PROBE)])[0] == quoted(PROBE)
    assert true_output(quoted(body, "Exact output"), "Run it", [shell(PROBE)])[0] == quoted(PROBE, "Exact output")
    assert true_output(quoted(body), "Run it", [shell(PROBE)])[1] == []
    long = "\n".join(f"line {n}" for n in range(90))
    text, changes = true_output(quoted("line 3\nline 5\nline 8"), ASKED, [shell(long)])
    assert "not the exact output" in text and changes
    assert true_output(quoted(PROBE.replace("0", "9")), ASKED, [shell("other\nthings")])[1] == []


def test_frames_around_reordered_output_stay():
    body = "$ python probe.py\n1.10 vs 1.2: 1\n1.2 vs 1.10: -1\n1.2 vs 1.2: 0\nexit code 0"
    assert true_output(quoted(body), ASKED, [shell(PROBE)])[0] == quoted(f"$ python probe.py\n{PROBE}\nexit code 0")


# The two streams of a command ------------------------------------------------------------------------------------------

@windows
def test_a_core_reply_shows_output_in_the_order_it_was_printed(tmp_path, place):  # noqa: F811
    (place / "probe.py").write_text("\n".join(f"print({line!r})" for line in PROBE.split("\n")), encoding="utf-8")
    wrong = quoted("1.2 vs 1.2: 0\n1.2 vs 1.10: -1\n1.10 vs 1.2: 1")
    asked, respond = script(completed(use("run_command", 1, command=f"& '{sys.executable}' probe.py")), completed(answer=wrong), completed(answer="Same as before."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        message = chat.say(ASKED)
        assert message["content"] == quoted(PROBE) and "in another order" in message["checks"][-1]["detail"]
        chat.say("And now?")
    sent = json.dumps(asked[-1]["input"])
    assert json.dumps(PROBE)[1:-1] in sent and json.dumps(wrong)[1:-1] not in sent


@windows
def test_output_and_errors_are_kept_apart_and_in_order(tmp_path, place):  # noqa: F811
    made = context(place, "full", backups=tmp_path / "backup")[0]
    (place / "two.py").write_text("import sys\nfor n in range(40):\n    print('out', n)\n    print('err', n, file=sys.stderr)\nsys.exit(3)", encoding="utf-8")
    record, text = run(made, "run_command", command=f"& '{sys.executable}' two.py")
    value = json.loads(record.output)
    assert value["output"].split("\n") == [f"out {n}" for n in range(40)] and value["errors"].split("\n") == [f"err {n}" for n in range(40)]
    assert value["exit_code"] == 3 and "[Error stream]\nerr 0" in text and text.startswith("Exit code 3\nout 0")
    record, text = run(made, "run_command", command="Get-Item missing.txt")
    value = json.loads(record.output)
    assert value["output"] == "" and "missing.txt" in value["errors"] and "CLIXML" not in value["errors"] and "No normal output." in text


@windows
def test_tests_that_report_on_the_error_stream_still_count(tmp_path, place):  # noqa: F811
    (place / "test_one.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n", encoding="utf-8")
    _, respond = script(completed(use("run_command", 1, command=f"& '{sys.executable}' -m unittest")), completed(answer="Both pass."))
    with app(tmp_path, respond) as api:
        message = Chat(api, place).say("Run the tests")
    value = json.loads(message["tool_runs"][0]["output"])
    assert "Ran 2 tests" in value["errors"] and not value["output"]
    assert message["work"]["tests"]["passed"] == 2 and message["work"]["tests"]["ok"]


# The whole way through a Thread reply ----------------------------------------------------------------------------------

def test_the_two_prompts_from_the_recheck(tmp_path):
    from datetime import timedelta

    from backend.identity import day_text
    from test_core_agent import engine
    from fastapi.testclient import TestClient
    from backend.app import create_app
    later = day_text(date.today() + timedelta(days=45))
    follow = f"45 days from today is {later}."
    mixed = f"**The sum of squares is 171,700.** Computed in Python as `sum(...)`.\n\n**45 days from today is {later}.**"
    _, respond = script(completed(answer=later), completed(answer=follow), completed(call("calculate", '{"expression":"sum(n**2 for n in range(2, 101, 2))"}', "c1")), completed(answer=mixed))
    with TestClient(create_app(tmp_path / "t.db", transport=engine(respond)), base_url="http://localhost") as api:
        url = "/api/conversations/" + api.post("/api/conversations", json={}).json()["id"]

        def say(text):
            assert api.post(url + "/generate", json={"content": text}).status_code == 200
            return api.get(url).json()["messages"][-1]
        say("What date and weekday is 45 days from today? Answer only with the date and weekday.")
        reply = say("Now answer the same question in a complete sentence beginning \"45 days from today is\".")
        assert reply["content"] == follow and not [check for check in reply["checks"] if check["status"] == "corrected"]
        reply = say("Add up the squares of the even numbers up to 100, then name the day in 45 days.")
        assert reply["content"].startswith(mixed) and "Python did not run for this reply. The calculator worked out 171,700." in reply["content"]


def test_lines_that_core_shortened_count_as_printed():
    run = NS(name="run_command", ok=True, inputs={}, output=json.dumps({"exit_code": 0, "output": "a\n[the line above came 3 times]\nb", "errors": ""}))
    whole = "Exact output:\n\n```text\na\na\na\nb\n```"
    assert true_output(whole, "exact output please", [run]) == (whole, [])
    assert true_output(whole.replace("a\na\na", "a\n[the line above came 3 times]"), "exact output please", [run])[0] == whole


@pytest.mark.parametrize("asked,expected", [("Audit how this project compares versions.", 1), ("Are there any bugs in tags.py?", 1), ("Add a health check.", 0)])
def test_the_rule_for_bugs_stands_next_to_a_request_to_judge(asked, expected):
    from backend import core_agent
    assert bool(core_agent.AUDIT.search(asked)) == bool(expected)


def test_two_streams_quoted_together_keep_every_line():
    run = shell("out 1\nout 2\nout 3", "err 1\nerr 2")
    mixed = quoted("out 1\nerr 1\nout 2\nerr 2\nout 3")
    answer, changes = true_output(mixed, ASKED, [run])
    assert answer.startswith(mixed.removesuffix("Done.")) and answer.endswith("Done.") and "In which order the two were mixed is not known" in answer and len(changes) == 1
    # Lines of one stream that changed places are still a mistake. Nothing may get lost in putting it right.
    answer, _ = true_output(quoted("out 2\nerr 1\nout 1\nerr 2\nout 3"), ASKED, [run])
    assert all(line in answer for line in ("out 1", "out 2", "out 3", "err 1", "err 2")) and answer.index("out 1") < answer.index("out 2")


def test_long_output_is_not_passed_off_as_complete():
    run = shell("line 1\nline 2\n\n… 5000 characters left out …\nline 98\nline 99")
    joined = quoted("line 1\nline 2\nline 98\nline 99")
    answer, changes = true_output(joined, ASKED, [run])
    assert "This is not the complete output" in answer and len(changes) == 1
    marked = quoted("line 1\nline 2\n…\nline 98\nline 99")
    assert true_output(marked, ASKED, [run]) == (marked, [])


@windows
def test_a_flood_on_both_streams_is_kept_from_both_ends(tmp_path, place):  # noqa: F811
    made = context(place, "full", backups=tmp_path / "backup")[0]
    (place / "flood.py").write_text("import sys\nfor n in range(9000):\n    print('out', n)\n    print('err', n, file=sys.stderr)\nsys.exit(5)", encoding="utf-8")
    record, _ = run(made, "run_command", command=f"& '{sys.executable}' flood.py")
    value = json.loads(record.output)
    for name, word in (("output", "out"), ("errors", "err")):
        lines = value[name].split("\n")
        assert lines[0] == f"{word} 0" and lines[-1] == f"{word} 8999" and sum("characters left out" in line for line in lines) == 1
        numbers = [int(line.split()[1]) for line in lines if line.startswith(word + " ") and line.split()[1].isdigit()]
        assert numbers == sorted(numbers)
    assert value["exit_code"] == 5


# Corrections, from the model to the saved chat --------------------------------------------------------------------------

def talk(tmp_path, *answers):
    from fastapi.testclient import TestClient

    from backend.app import create_app
    from test_core_agent import engine
    asked, respond = script(*(completed(answer=answer) for answer in answers))
    return asked, TestClient(create_app(tmp_path / "t.db", transport=engine(respond)), base_url="http://localhost")


def test_wrong_steps_never_reach_the_saved_reply_or_the_next_request(tmp_path):
    wrong = "```text\nDec 29 ──3 days──▶ Dec 31 ──31──▶ Jan 31 ──11──▶ Feb 12\n```"
    right = wrong.replace("3 days", "2 days").replace("11", "12")
    asked, client = talk(tmp_path, wrong, "Fine.")
    with client as api:
        url = "/api/conversations/" + api.post("/api/conversations", json={}).json()["id"]
        stream = api.post(url + "/generate", headers={"X-Barnum-Tool-Events": "2"}, json={"content": "Assuming today is December 29, 2026, show the steps to the date and weekday 45 days from today."}).text
        saved = api.get(url).json()["messages"][-1]
        assert saved["content"] == right and saved["checks"][-1]["detail"].startswith("The calendar has 2 days")
        # What the reader sees is taken back and replaced before the reply ends.
        assert "answer_reset" in stream and "3 days" not in stream[stream.rindex("answer_reset"):]
        api.post(url + "/generate", json={"content": "Thanks"})
    assert "3 days" not in json.dumps(asked[-1]["input"], ensure_ascii=False) and "2 days" in json.dumps(asked[-1]["input"], ensure_ascii=False)


def test_an_invented_today_holds_for_the_rest_of_the_chat(tmp_path):
    story = "In the story, 45 days from today is Saturday, February 15, 2020."
    _, client = talk(tmp_path, story, "Today is Wednesday, January 1, 2020.", "45 days from today is Saturday, February 15, 2020.", "Jan 1 ──31 days──▶ Jan 31 ──15──▶ Feb 15")
    with client as api:
        url = "/api/conversations/" + api.post("/api/conversations", json={}).json()["id"]
        # A chat with a name of its own gets none from the model, which would use up one of the answers above.
        api.patch(url, json={"title": "Dates"})

        def say(text):
            api.post(url + "/generate", json={"content": text})
            return api.get(url).json()["messages"][-1]["content"]
        assert say("In a story, today is January 1, 2020. What date is 45 days from today?") == story
        assert say("And which day does she wake up on?") == "Today is Wednesday, January 1, 2020."
        assert say("Say the first one again as a full sentence.") == "45 days from today is Saturday, February 15, 2020."
        assert say("Draw the steps in days.").startswith("Jan 1 ──30 days──▶ Jan 31")


def test_a_wrong_sum_from_a_question_about_the_weekday_is_put_right(tmp_path):
    from datetime import timedelta

    from backend.identity import day_text
    later = date.today() + timedelta(days=45)
    _, client = talk(tmp_path, f"45 days from today is {day_text(later + timedelta(days=1))}.")
    with client as api:
        url = "/api/conversations/" + api.post("/api/conversations", json={}).json()["id"]
        api.post(url + "/generate", json={"content": "What date and weekday is 45 days from today? Answer in a sentence beginning \"45 days from today is\"."})
        assert api.get(url).json()["messages"][-1]["content"] == f"45 days from today is {day_text(later)}."


@windows
def test_core_shows_and_remembers_what_it_put_right(tmp_path, place):  # noqa: F811
    asked, respond = script(completed(answer="Dec 29, 2026 → 3 days → Dec 31, 2026"), completed(answer="Yes."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        message = chat.say("How many days are left this year?")
        assert message["content"] == "Dec 29, 2026 → 2 days → Dec 31, 2026"
        assert message["checks"][-1]["detail"].startswith("The calendar") and message["checks"][-1]["status"] == "corrected"
        chat.say("Sure?")
    assert "3 days" not in json.dumps(asked[-1]["input"])
