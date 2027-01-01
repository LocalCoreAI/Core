"""Work that goes on next to a Core reply: programs in the background, words from the user, rules of a large request, and Git."""
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from backend import core_agent, core_git, core_rules
from backend.contracts import AppError
from test_agent import call, completed
from test_core_agent import Chat, app, outputs, script, use, windows

__all__ = ["windows"]


@pytest.fixture
def place(tmp_path):
    folder = tmp_path/"project"
    folder.mkdir()
    (folder/"server.py").write_text("import time\nprint('ready', flush=True)\nfor i in range(600):\n    time.sleep(.1)\n    print('tick', i, flush=True)\n", encoding="utf-8")
    return folder


PYTHON = f"& '{sys.executable}'" if sys.platform == "win32" else f"'{sys.executable}'"


def using(step, **arguments):
    return call("background_program", json.dumps(arguments), f"call_{step}")


def wait(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(.05)
    raise AssertionError("It did not happen in time")


def test_a_server_runs_on_while_core_works_and_ends_with_the_chat(tmp_path, place):
    asked, respond = script(
        completed(use("run_command", 1, command=f"{PYTHON} server.py", background=True)),
        completed(using(2, number=1, seconds=3)),
        completed(answer="The server runs."),
        completed(using(3, number=1, action="stop"), using(4, number=9)),
        completed(answer="Stopped."),
        completed(use("run_command", 5, command=f"{PYTHON} server.py", background=True)),
        completed(answer="It runs again."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        first = chat.say("Start the server")
        assert [run["ok"] for run in first["tool_runs"]] == [True, True], first["tool_runs"]
        assert "runs in the background" in outputs(asked[1])[0]
        assert "tick" in outputs(asked[2])[-1]
        program, = api.get(chat.url + "/programs").json()
        assert program["running"] and "ready" in program["output"]
        second = chat.say("Stop it")
        assert "still running in the background: program 1" in json.dumps(asked[3]["input"][-1])
        assert [run["ok"] for run in second["tool_runs"]] == [True, False]
        assert not api.get(chat.url + "/programs").json()[0]["running"]
        chat.say("Again")
        running = api.app.state.harness.programs.chats[chat.url.rsplit("/", 1)[1]].running()
        assert len(running) == 1
        assert api.delete(chat.url).status_code == 204
        wait(lambda: running[0].process.returncode is not None)


def test_a_program_that_cannot_start_shows_it_at_once(tmp_path, place):
    asked, respond = script(
        completed(use("run_command", 1, command=f"{PYTHON} -c \"raise SystemExit('no such port')\"", background=True)), completed(answer="It failed."))
    with app(tmp_path, respond) as api:
        run, = Chat(api, place).say("Start it")["tool_runs"]
        assert not run["ok"] and "no such port" in outputs(asked[1])[0] and "has ended" in outputs(asked[1])[0]


def test_core_closes_its_programs_when_it_closes(tmp_path, place):
    _, respond = script(completed(use("run_command", 1, command=f"{PYTHON} server.py", background=True)), completed(answer="Runs."))
    with app(tmp_path, respond) as api:
        Chat(api, place).say("Start it")
        program = next(iter(api.app.state.harness.programs.chats.values())).running()[0]
    assert program.process.returncode is not None


def test_words_reach_core_while_it_works(tmp_path, place):
    asked, respond = script(
        completed(use("run_command", 1, command=f"{PYTHON} -c \"import time; time.sleep(3)\"")),
        completed(answer="Done, in French too."))
    with app(tmp_path, respond) as api, ThreadPoolExecutor(1) as worker:
        chat = Chat(api, place)
        future = worker.submit(chat.say, "Do it")
        run = wait(lambda: next((m for m in api.get(chat.url).json()["messages"] if m["role"] == "assistant" and m["tool_runs"]), None))
        said = f"/api/generations/{run['id']}/say"
        assert api.post(said, json={"content": "Also in French"}).status_code == 202
        reply = future.result(30)
        assert reply["content"] == "Done, in French too." and [(note["text"], note["user"]) for note in reply["updates"]] == [("Also in French", True)]
        assert "Also in French" in json.dumps(asked[1]["input"])
        # Afterwards it is an ordinary message again.
        assert api.post(said, json={"content": "One more"}).status_code == 409


def test_words_during_the_reply_are_not_lost(tmp_path, place):
    chat = None

    def speaks(body):
        job = api.app.state.harness.job
        job.said.append("Add a readme")
        return completed(answer="Done.")
    asked, respond = script(speaks, completed(answer="Done, with a readme."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        reply = chat.say("Do it")
        assert reply["content"] == "Done, with a readme." and [note["text"] for note in reply["updates"]] == ["Done.", "Add a readme"]


RULES = "Build a tool in tool.py.\n" + "\n".join(f"- Option {n} must print the number {n} and nothing else." for n in range(20))


def test_only_a_request_with_many_rules_gets_a_long_plan_and_it_is_not_lost(tmp_path, place):
    assert len(core_rules.rules(RULES, place)) >= core_rules.MANY > len(core_rules.rules("Fix the typo in server.py. Keep the rest.", place))
    def only_thinks(body):
        done = completed()
        thought = json.dumps({"type": "response.reasoning_text.delta", "delta": " ".join(f"idea{n}" for n in range(2000))})
        return httpx.Response(200, headers=done.headers, text=f"data: {thought}\n\n" + done.text)
    write = completed(use("write_file", 1, path="tool.py", text="print(1)\n"))
    test = completed(use("run_command", 2, command=f"{PYTHON} tool.py"))
    asked, respond = script(only_thinks, write, test, completed(answer="Done."))
    with app(tmp_path, respond) as api:
        assert Chat(api, place).say(RULES)["content"] == "Done."
    told = json.dumps(asked[1]["input"][-1])
    assert "idea1999" in told and "call the tool now" in told and len(asked) == 4
    asked, respond = script(write, test, completed(answer="Done."))
    with app(tmp_path/"small", respond) as api:
        assert Chat(api, place).say("Write tool.py that prints 1")["content"] == "Done."
    assert asked[0]["reasoning_budget_tokens"] < 4096


def test_a_wordy_plan_is_shortened_not_refused(tmp_path, place):
    _, respond = script(completed(use("update_plan", 1, steps=[{"text": "x" * 400, "status": "doing"}], facts=["y" * 900] * 15)), completed(answer="Ok."), completed(use("update_plan", 2, steps=[{"text": "x", "status": "done"}])),
                        completed(answer="Ok."))
    with app(tmp_path, respond) as api:
        run = Chat(api, place).say("Plan it")["tool_runs"][0]
        value = json.loads(run["output"])
        assert run["ok"], run
        assert len(value["steps"][0]["text"]) == 160 and [len(fact) for fact in value["facts"]] == [300] * 12


def test_thinking_before_the_first_code_shares_one_pool(tmp_path, place):
    """Qwen used the larger allowance up in every single step when each of them got it."""
    def thinks(body):
        done = completed(use("list_files", len(asked), path="."))
        thought = json.dumps({"type": "response.reasoning_text.delta", "delta": " ".join(f"idea{n}" for n in range(4000))})
        return httpx.Response(200, headers=done.headers, text=f"data: {thought}\n\n" + done.text)
    asked, respond = script(thinks, thinks, completed(use("write_file", 9, path="tool.py", text="print(1)\n")), completed(answer="Done."), completed(answer="Done."), completed(answer="Done."))
    with app(tmp_path, respond) as api:
        Chat(api, place).say(RULES)
    first, second, third = (body.get("reasoning_budget_tokens") for body in asked[:3])
    assert first >= 4 * third and first > second and third in core_agent.THINKING.values(), (first, second, third)


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args], cwd=folder, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def repository(tmp_path):
    folder = tmp_path/"repository"
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "T")
    git(folder, "config", "user.email", "t@example.com")
    git(folder, "config", "core.autocrlf", "false")
    for name in ("a.txt", "b.txt", "c.txt"):
        (folder/name).write_bytes(b"one\ntwo\n")
    git(folder, "add", ".")
    git(folder, "commit", "-q", "-m", "First")
    return folder


def test_git_shows_what_changed_and_commits_only_what_was_chosen(repository):
    (repository/"a.txt").write_bytes(b"one\n2\nthree\n")
    (repository/"b.txt").unlink()
    (repository/"c.txt").write_bytes(b"staged\n")
    git(repository, "add", "c.txt")
    (repository/"new [1] é.txt").write_bytes(b"x\ny")
    (repository/".env").write_bytes(b"KEY=1\n")
    found = core_git.status(repository)
    files = {file["path"]: file for file in found["files"]}
    assert found["branch"] == "main" and {path: file["state"] for path, file in files.items()} == {
        "a.txt": "changed", "b.txt": "deleted", "c.txt": "changed", "new [1] é.txt": "new", ".env": "new"}
    assert (files["a.txt"]["added"], files["a.txt"]["removed"], files["new [1] é.txt"]["added"]) == (2, 1, 2)
    assert files[".env"]["private"] and not files["a.txt"]["private"]
    assert "+three" in core_git.difference(repository, "a.txt")["diff"] and "-two" in core_git.difference(repository, "b.txt")["diff"]
    assert core_git.difference(repository, "new [1] é.txt")["diff"] == "+x\n+y\n"
    made = core_git.commit(repository, "Second\n\nWith a body", ["a.txt", "b.txt", "new [1] é.txt"])
    assert made["title"] == "Second" and made["files"] == 3
    assert {file["path"] for file in core_git.status(repository)["files"]} == {"c.txt", ".env"}
    assert git(repository, "diff", "--cached", "--name-only").split() == ["c.txt"]


def test_git_refuses_what_it_should(repository, tmp_path):
    for path in ("../outside.txt", "a.txt", "-x"):
        with pytest.raises(AppError):
            core_git.difference(repository, path)
        with pytest.raises(AppError):
            core_git.commit(repository, "No", [path])
    for name in ("-d", "a..b", "", "missing"):
        with pytest.raises(AppError):
            core_git.switch(repository, name, False)
    plain = tmp_path/"plain"
    plain.mkdir()
    assert not core_git.status(plain)["repository"]
    (repository/".git/hooks").mkdir(exist_ok=True)
    (repository/".git/hooks/pre-commit").write_bytes(b"#!/bin/sh\necho not today >&2\nexit 1\n")
    (repository/".git/hooks/pre-commit").chmod(0o755)
    (repository/"new.txt").write_bytes(b"x\n")
    with pytest.raises(AppError, match="not today"):
        core_git.commit(repository, "Blocked", ["new.txt"])
    assert git(repository, "status", "--porcelain").strip() == "?? new.txt"


def test_git_in_a_new_repository_and_in_branches(repository, tmp_path):
    fresh = tmp_path/"fresh"
    fresh.mkdir()
    git(fresh, "init", "-q", "-b", "main")
    git(fresh, "config", "user.name", "T")
    git(fresh, "config", "user.email", "t@example.com")
    (fresh/"a.txt").write_bytes(b"x\n")
    assert core_git.difference(fresh, "a.txt")["diff"] == "+x\n"
    assert core_git.commit(fresh, "Start", ["a.txt"])["title"] == "Start"
    assert core_git.switch(repository, "idea/one", True)["branch"] == "idea/one"
    assert core_git.switch(repository, "main", False)["branch"] == "main" and set(core_git.branches(repository)) == {"main", "idea/one"}


def test_git_through_the_service(tmp_path, repository):
    _, respond = script()
    with app(tmp_path, respond) as api:
        chat = Chat(api, repository)
        (repository/"a.txt").write_bytes(b"new\n")
        assert [file["path"] for file in api.get(chat.url + "/git").json()["files"]] == ["a.txt"]
        assert "+new" in api.post(chat.url + "/git/diff", json={"path": "a.txt"}).json()["diff"]
        assert api.post(chat.url + "/git/commit", json={"message": " ", "paths": ["a.txt"]}).status_code == 422
        assert api.post(chat.url + "/git/commit", json={"message": "Change", "paths": ["a.txt"]}).json()["title"] == "Change"
        assert api.get(chat.url + "/git").json()["files"] == []
        thread = api.post("/api/conversations", json={}).json()["id"]
        assert api.get(f"/api/conversations/{thread}/git").status_code == 404


def test_looking_at_a_project_starts_none_of_its_filters(tmp_path):
    folder = tmp_path / "strange"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / ".gitattributes").write_text("*.txt filter=a=b\n")
    (folder / "one.txt").write_text("one\n")
    git(folder, "add", ".")
    git(folder, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "start")
    with (folder / ".git/config").open("a") as config:
        config.write('[filter "a=b"]\n\tclean = "echo ran >> proof; cat"\n\trequired = true\n')
    def look():
        (folder / "one.txt").write_text("two\n")
        return core_git.status(folder), core_git.difference(folder, "one.txt")
    found, shown = look()
    assert [file["path"] for file in found["files"]] == ["one.txt"] and "+two" in shown["diff"] and not (folder / "proof").exists()
    git(folder, "diff")
    assert (folder / "proof").exists(), "the filter of this test would not have run anyway"
