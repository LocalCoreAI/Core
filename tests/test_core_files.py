"""What commands change is listed and can be undone. The files and commands are real."""
import json
import os
import time
from pathlib import Path

import pytest

from backend import core_files, core_tools
from backend.core_files import only_reads
from test_core_agent import Chat, app, completed, context, place, run, script, use, windows  # noqa: F401

pytestmark = windows


def files(record):
    return {Path(file["path"]).name: (file["state"], file["added"], file["removed"], file["kept"]) for file in json.loads(record.output)["files"]}


def state(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}


@pytest.fixture
def made(tmp_path, place):  # noqa: F811
    return context(place, "full", backups=tmp_path / "backup")[0]


def test_a_command_that_changes_creates_deletes_and_moves_is_undone(tmp_path, place, made):  # noqa: F811
    (place / "keep").mkdir()
    (place / "keep" / "old.bin").write_bytes(bytes(range(256)))
    (place / "same.txt").write_text("same")
    start = state(place)
    record, text = run(made, "run_command", command="Add-Content app.py '# more'; Remove-Item -Recurse keep; mkdir new\\deep | Out-Null; Set-Content new\\deep\\made.txt hi; "
                                                    "Move-Item notes.md moved.md; [IO.File]::WriteAllText(\"$PWD\\same.txt\", 'same')")
    assert files(record) == {"app.py": ("changed", 1, 0, True), "old.bin": ("deleted", 0, 0, True), "made.txt": ("created", 1, 0, True),
                             "notes.md": ("deleted", 0, 1, True), "moved.md": ("created", 1, 0, True)}
    assert "[Files changed meanwhile: " in text and "app.py (changed)" in text
    result = core_tools.undo(tmp_path / "backup")
    assert len(result["restored"]) == 5 and not result["skipped"] and state(place) == start


def test_commands_and_file_tools_share_one_undo(tmp_path, place, made):  # noqa: F811
    start = state(place)
    run(made, "edit_file", path="app.py", old="a - b", new="a + b")
    run(made, "write_file", path="one.txt", text="1")
    run(made, "write_file", path="two.txt", text="2")
    run(made, "run_command", command="Add-Content app.py '# formatted'; Remove-Item one.txt; Add-Content two.txt more")
    run(made, "edit_file", path="app.py", old="# formatted", new="# by hand")
    # A file that Core made and removed again leaves nothing to undo.
    assert {Path(item["path"]).name for item in made.state["space"].saved.values()} == {"app.py", "two.txt"}
    assert not core_tools.undo(tmp_path / "backup")["skipped"] and state(place) == start


def test_moving_a_file_away_and_back_leaves_nothing(tmp_path, place, made):  # noqa: F811
    run(made, "run_command", command="Move-Item app.py b.py")
    run(made, "run_command", command="Move-Item b.py app.py")
    assert not made.state["space"].saved
    run(made, "run_command", command="Remove-Item app.py")
    assert core_tools.undo(tmp_path / "backup")["restored"] and b"a - b" in (place / "app.py").read_bytes()


def test_a_folder_in_the_place_of_a_file_is_undone(tmp_path, place, made):  # noqa: F811
    start = state(place)
    run(made, "run_command", command="Remove-Item app.py; mkdir app.py | Out-Null; Set-Content app.py\\x.txt hi")
    assert not core_tools.undo(tmp_path / "backup")["skipped"] and state(place) == start


def test_undo_leaves_alone_what_someone_changed_later(tmp_path, place, made):  # noqa: F811
    run(made, "run_command", command="Add-Content app.py x; Remove-Item notes.md; mkdir new | Out-Null; Set-Content new\\a.txt hi")
    (place / "app.py").write_text("mine")
    (place / "notes.md").write_text("mine too")
    (place / "new" / "own.txt").write_text("mine as well")
    result = core_tools.undo(tmp_path / "backup")
    assert sorted(Path(path).name for path in result["skipped"]) == ["app.py", "notes.md"]
    assert (place / "app.py").read_text() == "mine" and (place / "notes.md").read_text() == "mine too"
    assert (place / "new" / "own.txt").exists() and not (place / "new" / "a.txt").exists()


def test_what_cannot_be_put_back_is_listed_and_says_so(tmp_path, place, made, monkeypatch):  # noqa: F811
    monkeypatch.setattr(core_files, "COPY_BYTES", 100)
    (place / "big.txt").write_text("x" * 200)
    (place / ".env").write_text("KEY=hunter2")
    (place / "node_modules").mkdir()
    made.state["space"].allowed.add(core_tools.remembered("run_command", {"command": "Add-Content big.txt y; Add-Content .env z; Set-Content node_modules\\a.js 1", "folder": str(place)}))
    record, _ = run(made, "run_command", command="Add-Content big.txt y; Add-Content .env z; Set-Content node_modules\\a.js 1")
    assert files(record) == {"big.txt": ("changed", 0, 0, False), ".env": ("changed", 0, 0, False)}
    assert not made.state["space"].saved
    # Secrets are never copied, not even for a moment.
    assert not any(b"hunter2" in path.read_bytes() for path in (tmp_path / "backup").rglob("*") if path.is_file())


def test_looking_costs_no_copies(tmp_path, place, made):  # noqa: F811
    record, text = run(made, "run_command", command="Get-Content app.py; git status")
    assert not json.loads(record.output)["files"] and "Files changed" not in text and not (tmp_path / "backup" / "before").exists()
    for command in ("Get-ChildItem | Select-Object Name", "git diff; git log -3", "cat a.py | findstr x"):
        assert only_reads(command), command
    for command in ("cat a > b", "python x.py", "ls | % { rm $_ }", "git diff --output=x", "echo $(rm x)", "Get-Content a | Set-Content b", "git checkout .", "", "ls | Out-File x"):
        assert not only_reads(command), command


def test_a_folder_too_large_to_see_whole_invents_nothing(place, made, monkeypatch):  # noqa: F811
    for number in range(30):
        (place / f"f{number}.txt").write_text("x")
    monkeypatch.setattr(core_files, "MOST_FILES", -1)
    record, _ = run(made, "run_command", command="Add-Content f3.txt y")
    assert not json.loads(record.output)["files"]
    monkeypatch.undo()
    watch = core_files.Watch(place, place.parent / "store", set(), place.parent / "none", lambda path: False)
    watch.before(copy=True)
    (place / "f3.txt").write_text("changed")
    # The second look ends early, but files that are still there do not count as deleted.
    monkeypatch.setattr(core_files, "MOST_FILES", -1)
    assert [(item.path.name, item.state) for item in watch.after()] == [("f3.txt", "changed")]


def test_core_data_inside_the_folder_is_left_out(tmp_path, place):  # noqa: F811
    watch = core_files.Watch(place, tmp_path / "store", set(), place / "data", lambda path: False)
    (place / "data").mkdir()
    watch.before(copy=True)
    (place / "data" / "core.sqlite3").write_text("x")
    assert not watch.after()


def test_a_chat_lists_and_undoes_what_its_command_did(tmp_path, place):  # noqa: F811
    start = state(place)
    asked, respond = script(completed(use("run_command", 1, command="Set-Content app.py new; Set-Content made.txt hi")), completed(answer="Done."), completed(answer="I see."))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        message = chat.say("Do it")
        assert message["has_changes"] and {file["state"] for file in json.loads(message["tool_runs"][0]["output"])["files"]} == {"changed", "created"}
        kept = tmp_path / "data" / "core-backups" / message["id"]
        assert not (kept / "before").exists() and len(list(kept.glob("*.bak"))) == 1
        assert len(api.post(f"{chat.url}/undo/{message['id']}").json()["restored"]) == 2 and state(place) == start and not chat.last()["has_changes"]
        chat.say("Look again")
        assert "I undid your changes" in json.dumps(asked[2]["input"])


def test_a_stopped_command_can_be_undone(tmp_path, place):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    asked, respond = script(completed(use("run_command", 1, command="Set-Content app.py broken; ping -n 60 127.0.0.1")))
    with app(tmp_path, respond) as api:
        chat = Chat(api, place)
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(chat.say, "Start")
            until = time.monotonic() + 15
            while b"broken" not in (place / "app.py").read_bytes() and time.monotonic() < until:
                time.sleep(.02)
            api.post(f"/api/generations/{chat.last()['id']}/cancel").raise_for_status()
            message = future.result(20)
        assert message["status"] == "cancelled" and message["has_changes"]
        assert [os.path.basename(file["path"]) for file in json.loads(message["tool_runs"][0]["output"])["files"]] == ["app.py"]
        assert api.post(f"{chat.url}/undo/{message['id']}").json()["restored"] and b"a - b" in (place / "app.py").read_bytes()
