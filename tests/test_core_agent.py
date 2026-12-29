"""Core chats: their own tools, permissions, timeline and context. The model is simulated, the files and commands are real."""
import asyncio
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import core_agent, core_context, core_tools
from backend.app import create_app
from backend.contracts import AppError, PromptMessage, Settings
from backend.core_context import Working
from backend.core_tools import CORE_TOOLS, Space
from backend.tool_registry import ToolCall, ToolContext, ToolOutput, execute
from test_agent import call, completed

windows = pytest.mark.skipif(sys.platform != "win32", reason="Core works on Windows")
CONTEXT = 32768


def engine(respond, *, context=CONTEXT, model="qwen4", count=None):
    """An engine whose token count grows with what it is sent."""
    def handle(request):
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"service": "strata"})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": model, "context_length": context}]})
        if path == "/v1/messages/count_tokens":
            return httpx.Response(200, json={"input_tokens": count(request.content) if count else len(request.content) // 4})
        if path == "/metrics":
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        return respond(body) if body.get("stream") else httpx.Response(200, json={"output": []})
    return httpx.MockTransport(handle)


def use(name, number, **arguments):
    return call(name, json.dumps(arguments), f"call_{number}")


def script(*steps):
    """Plays one prepared answer per request and keeps what was asked."""
    asked, left = [], iter(steps)

    def respond(body):
        asked.append(body)
        step = next(left)
        return step(body) if callable(step) else step
    return asked, respond


class Chat:
    def __init__(self, api, folder, access="full"):
        self.api = api
        made = api.post("/api/conversations", json={"kind": "core", "folder": str(folder), "access": access})
        assert made.status_code == 201, made.text
        self.url = "/api/conversations/" + made.json()["id"]

    def say(self, text, **options):
        reply = self.api.post(self.url + "/generate", json={"content": text, **options})
        assert reply.status_code == 200, reply.text
        return self.last()

    def last(self):
        return self.api.get(self.url).json()["messages"][-1]

    def say_and_answer(self, text, decide):
        """Sends a message and answers each approval with (allow, remember)."""
        seen = []
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(self.say, text)
            for _ in range(1500):
                if future.done():
                    break
                if gate := self.api.get("/api/approval").json():
                    run = next(r for r in self.last()["tool_runs"] if r["status"] == "running")
                    seen.append(run["name"])
                    allow, remember = decide(run)
                    self.api.post(f"/api/generations/{gate['generation']}/approval/{gate['key']}?allow={str(allow).lower()}&remember={str(remember).lower()}").raise_for_status()
                time.sleep(.01)
            return future.result(20), seen


@pytest.fixture
def place(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "app.py").write_bytes(b"def add(a, b):\r\n    return a - b\r\n")
    (folder / "notes.md").write_text("Read me", encoding="utf-8")
    return folder


def app(tmp_path, respond, **options):
    return TestClient(create_app(tmp_path / "data" / "core.db", transport=engine(respond, **options)), base_url="http://localhost")


def outputs(body):
    return [item["output"] for item in body["input"] if item.get("type") == "function_call_output"]


@windows
def test_a_fix_from_first_look_to_checked_result(tmp_path, place):
    asked, respond = script(
        completed(use("search_text", 1, text="def add"), use("read_file", 2, path="app.py"), answer="Let me look at the function."),
        completed(use("edit_file", 3, path="app.py", old="return a - b", new="return a + b"), answer="The sign is wrong. Fixing it."),
        completed(use("run_command", 4, command=f"& '{sys.executable}' -c \"import app; print(app.add(2, 3))\"")),
        completed(answer="Fixed. `add` now returns the sum."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        message = chat.say("add() gives the wrong result")
        assert message["status"] == "complete" and message["content"] == "Fixed. `add` now returns the sum."
        assert [run["name"] for run in message["tool_runs"]] == ["search_text", "read_file", "edit_file", "run_command"]
        assert all(run["ok"] for run in message["tool_runs"]), message["tool_runs"]
        # Line ends stay as they were.
        assert (place / "app.py").read_bytes() == b"def add(a, b):\r\n    return a + b\r\n"
        change = json.loads(message["tool_runs"][2]["output"])
        assert (change["added"], change["removed"]) == (1, 1) and "+    return a + b" in change["diff"]
        assert "5" in json.loads(message["tool_runs"][3]["output"])["output"]
        # What the model said between the steps is part of the timeline, not of the reply.
        assert [(note["text"], note["tools"]) for note in message["updates"]] == [("Let me look at the function.", 0), ("The sign is wrong. Fixing it.", 2)]
        assert message["has_changes"] and message["metrics"]["core_context_budget"]["value"] == int(CONTEXT * .7)
        first = asked[0]["input"]
        assert "coding agent" in first[0]["content"] and "app.py" in first[1]["content"]
        assert {tool["name"] for tool in asked[0]["tools"]} >= {"read_file", "write_file", "edit_file", "run_command", "update_plan"}
        assert "app.py:1: def add(a, b):" in outputs(asked[1])[0]
        # Undo puts the file back, and the next request tells the model.
        undone = api.post(f"{chat.url}/undo/{message['id']}").json()
        assert len(undone["restored"]) == 1 and b"a - b" in (place / "app.py").read_bytes()
        assert api.post(f"{chat.url}/undo/{message['id']}").json() == {"restored": [], "skipped": []}


@windows
def test_the_next_request_remembers_steps_and_an_edit_starts_over(tmp_path, place):
    asked, respond = script(
        completed(use("read_file", 1, path="notes.md")), completed(answer="It says read me."),
        completed(answer="As before."), completed(answer="Again."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        chat.say("What do the notes say?")
        chat.say("And now?")
        assert "Read me" in outputs(asked[2])[0]
        assert "The working folder at the start" not in asked[2]["input"][-1]["content"]
        user = next(m for m in reversed(api.get(chat.url).json()["messages"]) if m["role"] == "user")
        api.post(chat.url + "/generate", json={"mode": "edit", "message_id": user["id"], "content": "Other question"}).raise_for_status()
        last = asked[3]["input"]
        assert not outputs(asked[3]) and "It says read me." in json.dumps(last) and "And now?" not in json.dumps(last)
        kinds = {row["title"]: row for row in api.get("/api/conversations").json()}
        assert all(row["kind"] == "core" and row["folder"] == str(place.resolve()) for row in kinds.values()) and len(kinds) == 2


@windows
@pytest.mark.parametrize("access,expected", [("edit", ["run_command"]), ("ask", ["edit_file", "run_command"]), ("full", [])])
def test_who_decides(tmp_path, place, access, expected):
    _, respond = script(
        completed(use("edit_file", 1, path="app.py", old="a - b", new="a + b")),
        completed(use("run_command", 2, command="Write-Output hi")),
        completed(answer="Done."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place, access)
        message, seen = chat.say_and_answer("Fix it", lambda run: (True, False))
        assert seen == expected and message["content"] == "Done." and all(run["ok"] for run in message["tool_runs"])


@windows
def test_a_declined_step_does_not_happen_and_a_remembered_one_is_not_asked_again(tmp_path, place):
    asked, respond = script(
        completed(use("run_command", 1, command="Set-Content made.txt hi")), completed(answer="You declined it."),
        completed(use("run_command", 2, command="Write-Output one")), completed(use("run_command", 3, command="Write-Output one")),
        completed(use("run_command", 4, command="Write-Output two")), completed(answer="Done."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place, "edit")
        message, seen = chat.say_and_answer("Go", lambda run: (False, True))
        assert seen == ["run_command"] and message["tool_runs"][0]["error_code"] == "denied" and not (place / "made.txt").exists()
        message, seen = chat.say_and_answer("Go on", lambda run: (True, True))
        assert seen == ["run_command", "run_command"] and [run["ok"] for run in message["tool_runs"]] == [True, True, True]


@windows
def test_a_read_only_chat_has_no_way_to_change_anything(tmp_path, place):
    asked, respond = script(completed(use("write_file", 1, path="x.txt", text="x")), completed(answer="I cannot change files here."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place, "read")
        message = chat.say("Write x.txt")
        assert not {"write_file", "edit_file", "run_command"} & {tool["name"] for tool in asked[0]["tools"]}
        assert not message["tool_runs"][0]["ok"] and not (place / "x.txt").exists()


def context(folder, access="edit", answer=True, **more):
    space = Space(folder=folder.resolve(), access=access, data=(folder.parent / "data").resolve(), **more)
    seen = []

    async def approve(run):
        seen.append(run.name)
        return answer
    made = ToolContext(Settings(tool_permissions=("core",)), state={"space": space, "approve": approve})
    return made, seen


def run(made, name, **arguments):
    output, record = asyncio.run(execute(ToolCall(call_id="c", name=name, arguments=json.dumps(arguments)), CORE_TOOLS, made))
    return record, output.output


@windows
def test_paths_cannot_leave_the_rules(tmp_path, place):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    # A link inside the folder leads outside it, so writing through it asks like any other outside path.
    subprocess.run(["cmd", "/c", "mklink", "/J", str(place / "link"), str(outside)], check=True, capture_output=True)
    made, seen = context(place, answer=False)
    for path in ("..\\elsewhere\\new.txt", "link\\new.txt", str(outside / "new.txt"), ".git\\hooks\\pre-commit"):
        record, _ = run(made, "write_file", path=path, text="x")
        assert record.error_code == "denied", path
    assert len(seen) == 4 and not (outside / "new.txt").exists() and not (place / ".git").exists()
    for path in ("\\\\server\\share\\x", "//server/x", "\\\\?\\C:\\x", "CON", "nul.txt", "C:relative.txt", "app.py:hidden", ""):
        record, _ = run(made, "write_file", path=path, text="x")
        assert record.error_code in ("invalid_path", "invalid_arguments"), path
    record, _ = run(made, "write_file", path=str(tmp_path / "data" / "core.sqlite3"), text="x")
    assert record.error_code == "invalid_path" and len(seen) == 4
    # Listing does not follow the link.
    assert "keep.txt" not in run(made, "find_files", pattern="*")[1]


@windows
def test_secrets_always_ask_even_with_full_access(place):
    for name in (".env", ".env.local", "server.pem", "id_ed25519", ".git-credentials"):
        (place / name).write_text("token=hidden")
    (place / ".env.example").write_text("token=")
    made, seen = context(place, "full", answer=False)
    for name in (".env", ".env.local", "server.pem", "id_ed25519", ".git-credentials"):
        record, text = run(made, "read_file", path=name)
        assert record.error_code == "denied" and "hidden" not in text
    assert len(seen) == 5 and run(made, "read_file", path=".env.example")[0].ok
    text = run(made, "search_text", text="token")[1]
    assert "hidden" not in text and "5 files" in text


@windows
def test_a_drive_or_profile_is_too_broad_to_change_without_asking(place):
    for folder in (Path(place.anchor), Path.home(), Path.home().parent, Path(os.environ["SystemRoot"])):
        assert Space(folder=folder.resolve(), access="edit", data=place).broad, folder
    assert not Space(folder=place.resolve(), access="edit", data=place / "data").broad


@windows
def test_edits_are_exact_and_whole_files_are_read_first(place):
    made, _ = context(place, "full")
    record, text = run(made, "write_file", path="app.py", text="x = 1\n")
    assert record.error_code == "read_first"
    assert run(made, "read_file", path="app.py")[0].ok
    (place / "app.py").write_bytes(b"def add(a, b):\r\n    return a * b\r\n")
    assert run(made, "write_file", path="app.py", text="x = 1\n")[0].error_code == "read_first"
    record, text = run(made, "edit_file", path="app.py", old="  return a  * b", new="return 1")
    assert record.error_code == "not_found" and "return a * b" not in text or "line" in text
    (place / "two.txt").write_text("same\nsame\n")
    assert run(made, "edit_file", path="two.txt", old="same", new="other")[0].error_code == "not_unique"
    assert run(made, "edit_file", path="two.txt", old="same", new="other", all=True)[0].ok
    assert (place / "two.txt").read_text() == "other\nother\n"
    # An edit over several lines works in a file with Windows line ends.
    assert run(made, "edit_file", path="app.py", old="def add(a, b):\n    return a * b", new="def add(a, b):\n    return a + b")[0].ok
    assert (place / "app.py").read_bytes() == b"def add(a, b):\r\n    return a + b\r\n"
    (place / "old.txt").write_bytes("caf\xe9".encode("cp1252"))
    assert run(made, "edit_file", path="old.txt", old="caf", new="Caf")[0].ok and (place / "old.txt").read_bytes() == b"Caf\xe9"
    assert run(made, "edit_file", path="old.txt", old="Caf", new="✓")[0].error_code == "encoding"
    (place / "b.bin").write_bytes(b"\x00\x01")
    assert run(made, "read_file", path="b.bin")[0].error_code == "binary"


@windows
def test_undo_leaves_later_changes_alone(tmp_path, place):
    made, _ = context(place, "full", backups=tmp_path / "backup")
    run(made, "edit_file", path="app.py", old="a - b", new="a + b")
    run(made, "edit_file", path="notes.md", old="Read", new="Write")
    run(made, "write_file", path="new/made.txt", text="made")
    (place / "notes.md").write_text("Changed by hand")
    result = core_tools.undo(tmp_path / "backup")
    assert [Path(p).name for p in result["restored"]] == ["app.py", "made.txt"] and [Path(p).name for p in result["skipped"]] == ["notes.md"]
    assert b"a - b" in (place / "app.py").read_bytes() and not (place / "new" / "made.txt").exists()
    assert (place / "notes.md").read_text() == "Changed by hand"
    # What was undone is still there for anyone who needs it.
    assert b"a + b" in (tmp_path / "backup" / "undone-0-app.py").read_bytes()
    with pytest.raises(AppError):
        core_tools.undo(tmp_path / "missing")


@windows
def test_commands_do_not_get_cores_key_and_end_on_time(place, monkeypatch):
    monkeypatch.setenv("CORE_SESSION", "secret-token")
    monkeypatch.setenv("WORKBENCH_PROVIDER_API_KEY", "secret-token")
    made, _ = context(place, "full")
    _, text = run(made, "run_command", command="Get-ChildItem Env: | Out-String -Width 300; (Get-Location).Path")
    assert "secret-token" not in text
    assert "CC_SCRIPT" not in text
    assert str(place.resolve()) in text
    record, text = run(made, "run_command", command="Write-Output 'é ✓'; cmd /c exit 3")
    assert not record.ok and "Exit code 3" in text and "é ✓" in text
    started = time.monotonic()
    record, text = run(made, "run_command", command="Write-Output begin; ping -n 30 127.0.0.1", seconds=1)
    assert time.monotonic() - started < 12 and "without finishing" in text and "begin" in text
    record, text = run(made, "run_command", command="1..9000 | % { \"line $_ of a long output\" }")
    assert record.ok and "left out" in text and "line 1 of" in text and "line 9000 of" in text and len(text) < 20_000


@windows
def test_searching_is_bounded_and_skips_generated_folders(place):
    (place / "node_modules").mkdir()
    (place / "node_modules" / "x.js").write_text("needle")
    (place / "src").mkdir()
    (place / "src" / "a.ts").write_text("Needle\n" * 40)
    made, _ = context(place)
    record, text = run(made, "search_text", text="needle|return")
    assert "src/a.ts:1: Needle" in text and "node_modules" not in text and "app.py:2" in text and "More matches" in text
    assert "a.ts" not in run(made, "search_text", text="Needle", files="*.py")[1]
    for pattern in ("*.ts", "src/*.ts", "**/*.ts", "src/**/*.ts", "a.t"):
        assert "src/a.ts" in run(made, "find_files", pattern=pattern)[1], pattern
    listing = run(made, "list_files")[1]
    assert "node_modules/  (not opened)" in listing and "a.ts" in listing


# Context -----------------------------------------------------------------------------------------------------------

@windows
def test_a_long_job_stays_inside_its_budget(tmp_path, place):
    """Forty large results pass through a chat that may hold about 11,000 tokens."""
    for n in range(40):
        (place / f"part{n}.txt").write_text(f"part {n}\n" + "some words that take room\n" * 380)
    sizes, summaries = [], []

    def respond(body):
        size = len(json.dumps(body["input"])) // 4
        if "record of a coding session" in body["input"][0]["content"]:
            summaries.append(body)
            return completed(answer="Goal: read all parts\nFindings: every part holds the same words.")
        sizes.append(size)
        done = sum(1 for item in sizes) - 1
        if done < 40:
            return completed(use("read_file", done, path=f"part{done}.txt"))
        assert "Read all forty parts and count them" in json.dumps(body["input"])
        return completed(answer="There are 40 parts.")
    with app(tmp_path, respond, context=16384) as api:
        chat = Chat(api, place)
        message = chat.say("Read all forty parts and count them")
        assert message["content"] == "There are 40 parts.", message
        budget = message["metrics"]["core_context_budget"]["value"]
        assert max(sizes) < 16384 and max(sizes[5:]) <= budget * 1.2
        tidied = [run for run in message["tool_runs"] if run["name"] == "compact"]
        assert tidied and all(json.loads(run["output"])["after"] < json.loads(run["output"])["before"] for run in tidied)
        assert len([run for run in message["tool_runs"] if run["name"] == "read_file" and run["ok"]]) == 40
        assert summaries


def history(calls=12, size=4000):
    items = [PromptMessage(role="user", content="Fix the parser. Never touch setup.py.")]
    for n in range(calls):
        items += [PromptMessage(role="assistant", content=f"Step {n}"), ToolCall(call_id=f"c{n}", name="read_file", arguments=json.dumps({"path": f"f{n}.py"})),
                  ToolOutput(call_id=f"c{n}", output=f"{n}" * size)]
    working = Working(items)
    working.facts.ask("Fix the parser. Never touch setup.py.")
    return working


class Writer:
    def __init__(self, answer="Goal: fix the parser"):
        self.answer, self.asked = answer, []

    async def stream(self, messages, settings):
        from backend.providers import ProviderEvent
        self.asked.append((messages, settings))
        if self.answer is None:
            raise AppError("down", 502)
        yield ProviderEvent("answer", text=self.answer)
        yield ProviderEvent("finished", finish_reason="stop")


def intact(items):
    calls = [item.call_id for item in items if isinstance(item, ToolCall)]
    results = [item.call_id for item in items if isinstance(item, ToolOutput)]
    return sorted(calls) == sorted(results) and all(
        any(isinstance(before, ToolCall) and before.call_id == item.call_id for before in items[:at]) for at, item in enumerate(items) if isinstance(item, ToolOutput))


def test_old_results_go_first_and_no_model_is_needed_for_that():
    working, writer = history(), Writer()
    used = core_context.tokens(working.items)
    done = asyncio.run(core_context.shrink(writer, Settings(), working, used, used - 500, 32768, instant=True))
    assert done["kind"] == "cleared" and done["after"] < used and not writer.asked
    assert intact(working.items) and sum(item.output.startswith(core_context.CLEARED) for item in working.items if isinstance(item, ToolOutput)) == 6
    assert "path=f0.py" in working.items[3].output and working.items[-1].output == "11" * 4000


@pytest.mark.parametrize("answer", ["Goal: fix the parser\nOpen: line 4", None, ""])
def test_a_summary_keeps_the_request_and_facts_even_when_the_model_fails(answer):
    from backend.contracts import ToolRun
    working = history(40, 6000)
    working.facts.add(ToolRun(name="edit_file", ok=True, output='{"path":"C:\\\\p\\\\parser.py","added":4,"removed":1}', duration_ms=1))
    working.facts.add(ToolRun(name="run_command", ok=False, error_code="unsuccessful_result", output='{"exit_code":1}', inputs={"command": "pytest"}, duration_ms=1))
    writer = Writer(answer)
    used = core_context.tokens(working.items)
    done = asyncio.run(core_context.shrink(writer, Settings(), working, used, 9000, 32768, instant=True))
    first = working.items[0].content
    assert done["kind"] == "summarized" and core_context.tokens(working.items) < 9000 and intact(working.items)
    assert "Never touch setup.py" in first and "parser.py (+4 -1)" in first and "pytest  →  exit 1" in first
    assert ("Open: line 4" in first) is bool(answer)
    messages, settings = writer.asked[0]
    assert settings.reasoning == "instant" and core_context.tokens(messages) < 32768
    # The copy survives being saved.
    again = Working.load(working.dump())
    assert again.items == working.items and again.facts == working.facts
    assert Working.load("{}") is None and Working.load("nonsense") is None


def test_interrupted_calls_get_a_result():
    items = [ToolCall(call_id="a", name="x", arguments="{}"), ToolCall(call_id="b", name="x", arguments="{}"), ToolOutput(call_id="a", output="1"),
             PromptMessage(role="user", content="next"), ToolOutput(call_id="lost", output="2")]
    fixed = core_context.paired(items)
    assert intact(fixed) and fixed[-1].content == "next" and len(fixed) == 5


@windows
def test_the_user_can_tidy_up_and_choose_a_budget(tmp_path, place):
    for n in range(5):
        (place / f"part{n}.txt").write_text("words and more words\n" * 300)
    _, respond = script(completed(*(use("read_file", n, path=f"part{n}.txt") for n in range(5))), completed(answer="Read."),
                        completed(answer="Goal: read parts"), completed(answer="Yes."))
    with app(tmp_path, respond) as api:
        settings = api.get("/api/settings").json() | {"core_context": 12000}
        assert api.put("/api/settings", json=settings).json()["core_context"] == 12000
        chat = Chat(api, place)
        assert chat.say("Read the parts")["metrics"]["core_context_budget"]["value"] == 12000
        done = api.post(chat.url + "/compact").json()
        assert done["kind"] == "summarized" and done["after"] < done["before"] / 2
        assert chat.say("Do you still know?")["content"] == "Yes."
        thread = api.post("/api/conversations").json()["id"]
        assert api.post(f"/api/conversations/{thread}/compact").status_code == 409


# When the model stumbles --------------------------------------------------------------------------------------------

@windows
def test_core_recovers_from_promises_repeats_and_unknown_tools(tmp_path, place):
    asked, respond = script(
        completed(answer="I'll read the file now."),
        completed(use("read_file", 1, path="app.py")), completed(use("read_file", 2, path="app.py")), completed(use("open_file", 3, path="app.py")),
        completed(answer="It subtracts."))
    with app(tmp_path, respond) as api:
        message = Chat(api, place).say("What does app.py do?")
        assert message["content"] == "It subtracts."
        assert [r["error_code"] for r in message["tool_runs"]] == [None, "repeated_call", "unavailable"] or message["tool_runs"][0]["ok"]
        assert "Go ahead" in asked[1]["input"][-1]["content"] and "Use one of" in outputs(asked[4])[-1]
        assert message["updates"][0]["text"] == "I'll read the file now."


@windows
def test_stopping_keeps_what_was_done(tmp_path, place):
    asked, respond = script(completed(use("run_command", 1, command="Set-Content made.txt hi; ping -n 60 127.0.0.1")), completed(answer="It was stopped."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(chat.say, "Start")
            for _ in range(600):
                if (place / "made.txt").exists():
                    break
                time.sleep(.02)
            started = time.monotonic()
            api.post(f"/api/generations/{chat.last()['id']}/cancel").raise_for_status()
            message = future.result(20)
        assert time.monotonic() - started < 12
        assert message["status"] == "cancelled" and message["tool_runs"][0]["status"] == "cancelled"
        chat.say("What happened?")
        assert "Stopped" in json.dumps(asked[1]["input"])


@windows
def test_core_needs_a_folder_and_a_model_with_tools(tmp_path, place):
    with app(tmp_path, lambda body: completed(answer="x"), model="other") as api:
        chat = Chat(api, place)
        reply = api.post(chat.url + "/generate", json={"content": "Hi"})
        assert reply.status_code == 422 and "can use tools" in reply.json()["detail"]
        empty = api.post("/api/conversations", json={"kind": "core"}).json()["id"]
        assert "folder" in api.post(f"/api/conversations/{empty}/generate", json={"content": "Hi"}).json()["detail"]
        assert api.post("/api/conversations", json={"kind": "core", "folder": str(place / "nope")}).status_code == 422
        assert api.post("/api/conversations", json={"kind": "core", "folder": "\\\\server\\x"}).status_code == 422
        changed = api.patch(f"/api/conversations/{empty}/core", json={"folder": str(place), "access": "read"}).json()
        assert changed["access"] == "read" and changed["folder"] == str(place.resolve())
        thread = api.post("/api/conversations").json()
        assert thread["kind"] == "thread" and api.patch(f"/api/conversations/{thread['id']}/core", json={"access": "full"}).status_code == 409


def test_project_rules_are_used_and_the_prompt_stays_short(place):
    (place / "AGENTS.md").write_text("Use tabs.\n" + "x" * 9000)
    notes = core_agent.project_notes(place.resolve())
    assert "Use tabs." in notes and len(notes) < 6300
    assert len(core_agent.PROMPT) < 3600
    schemas = sum(len(json.dumps(tool.spec().parameters)) + len(tool.description) for tool in CORE_TOOLS)
    assert schemas < 9000
