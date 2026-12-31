import asyncio
import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import sandbox
from backend.app import create_app
from backend.contracts import Contract, ProviderConfig, Settings
from backend.store import Store
from backend.python_tool import PYTHON, python_checks
from backend.tool_registry import Tool, ToolCall, ToolContext, ToolFailure, ToolRegistry, execute
from backend.tools import REGISTRY
from backend.tool_routing import select_tools


def call(name, arguments, call_id):
    return {"type": "function_call", "status": "completed", "name": name, "arguments": arguments, "call_id": call_id}


def completed(*items, answer=None):
    packets = [{"type": "response.output_text.delta", "delta": answer}] if answer else []
    packets.append({"type": "response.completed", "response": {
        "output": items,
        "usage": {"input_tokens": 450, "output_tokens": 56, "output_tokens_details": {"reasoning_tokens": 12}},
    }})
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                          text="".join(f"data: {json.dumps(packet)}\n\n" for packet in packets))


def naming(body) -> bool:
    """Core names a new chat in the background. That request is not part of the reply a test looks at, and when it comes depends on how busy the PC is."""
    return "Name this chat for the sidebar" in json.dumps(body["input"][-1])


def fake_engine(generation):
    def respond(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={"service": "strata"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen4", "context_length": 8192}]})
        if request.url.path == "/v1/messages/count_tokens":
            return httpx.Response(200, json={"input_tokens": 450})
        if request.url.path == "/metrics":
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        if not body.get("stream"):
            return httpx.Response(200, json={"output": []})
        if naming(body):
            return completed(answer="A chat")
        return generation(body)
    return httpx.MockTransport(respond)


def test_capability_discovery_and_partial_tool_failures(tmp_path):
    class Text(Contract):
        text: str

    echo = Tool("echo", "Echo", "Return a string.", Text, Text, lambda value, _: value, parallel_safe=True,
                capabilities=frozenset({"echo"}))
    registry = ToolRegistry((*REGISTRY.tools.values(), echo))
    requests = []

    def stream(body):
        requests.append(body)
        if len(requests) == 1:
            assert "echo" not in [tool["name"] for tool in body["tools"]]
            return completed(call("request_tools", '{"capabilities":["echo","missing"]}', "discover"))
        if len(requests) == 2:
            assert "echo" in [tool["name"] for tool in body["tools"]]
            assert json.loads(body["input"][-1]["output"]) == {"enabled": ["echo"], "unavailable": ["missing"]}
            return completed(call("echo", '{"text": 42}', "bad"), call("echo", '{"text":"hello"}', "good"))
        assert json.loads(body["input"][-2]["output"])["code"] == "invalid_arguments"
        assert json.loads(body["input"][-1]["output"]) == {"text": "hello"}
        return completed(answer="hello")

    with TestClient(create_app(tmp_path / "agent.sqlite", transport=fake_engine(stream), registry=registry),
                    base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()["id"]
        endpoint = f"/api/conversations/{chat}"
        reply = client.post(endpoint + "/generate", json={
            "content": "Check this and echo the result.", "tools": ["calculate"],
            "settings": {"verification": "auto", "reasoning": "instant"},
        })
        assert '"type":"tool_update"' in reply.text
        assistant = client.get(endpoint).json()["messages"][-1]
        assert assistant["status"] == "complete"
        assert assistant["content"] == "hello"
        assert assistant["metrics"]["inference_rounds"]["value"] == 3
        assert assistant["metrics"]["tools_failed"]["value"] == 1
        assert assistant["context"]["policy"]["tool_selection"]["echo"] == "Requested by model"
        assert assistant["tool_runs"][-1]["display_name"] == "Echo"
        assert any(tool["name"] == "echo" for tool in client.get("/api/tools").json())


@pytest.mark.parametrize("retry_as_tool", [True, False])
def test_failed_independent_verification_drives_a_correction(tmp_path, monkeypatch, retry_as_tool):
    executions = []
    supplied = "from candidate import square\nassert square(4) == 16"

    async def available():
        return None

    async def fake_run(files, entry, artifacts):
        executions.append((files, entry))
        if entry == "barnum_check.py":
            assert files["barnum_tests.py"] == supplied
            if "* x" not in files["candidate.py"]:
                return sandbox.SandboxResult(exit_code=1, stdout="", stderr="AssertionError", truncated=False,
                                             artifacts={}, omitted_artifacts=[])
            import re

            marker = re.search(r"print\('(barnum-tests-[a-f0-9]+)'\)", files[entry])[1]
            return sandbox.SandboxResult(exit_code=0, stdout=marker + "\n", stderr="", truncated=False,
                                         artifacts={}, omitted_artifacts=[])
        return sandbox.SandboxResult(exit_code=0, stdout="", stderr="", truncated=False,
                                     artifacts={}, omitted_artifacts=[])

    from dataclasses import replace

    registry = ToolRegistry([replace(tool, availability=available) if tool.name == "python" else tool
                             for tool in REGISTRY.tools.values()])
    monkeypatch.setattr(sandbox, "run_python", fake_run)
    requests = []
    candidate = "def square(x):\n    return x * x"

    def stream(body):
        requests.append(body)
        assert supplied not in json.dumps(body)
        if len(requests) == 1:
            assert body["tool_choice"] == {"type": "function", "name": "python"}
            return completed(call("python", json.dumps({"code": "def square(x):\n    return x + x"}), "attempt1"))
        assert body["tool_choice"] == {"type": "function", "name": "python"}
        assert json.loads(body["input"][-1]["output"])["verification"]["status"] == "failed"
        if retry_as_tool:
            return completed(call("python", json.dumps({"code": candidate}), "attempt2"))
        fence = chr(96) * 3
        return completed(answer=f"Passed all tests.\n{fence}python\n{candidate}\n{fence}")

    with TestClient(create_app(tmp_path / "verify.sqlite", transport=fake_engine(stream), registry=registry),
                    base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()["id"]
        endpoint = f"/api/conversations/{chat}"
        reply = client.post(endpoint + "/generate", json={
            "content": "Write square in Python. Return one Python code block.",
            "verification_tests": supplied, "allow_execution": True,
            "settings": {"verification": "auto", "auto_verify": True, "tool_permissions": ["sandbox_python"]},
        })
        assert '"type":"verification_update"' in reply.text
        assert len(requests) == 2 and len(executions) == (4 if retry_as_tool else 3)
        assistant = client.get(endpoint).json()["messages"][-1]
        assert assistant["status"] == "complete"
        assert candidate in assistant["content"]
        assert "Passed all tests." not in assistant["content"]
        assert assistant["verification_report"]["attempt"] == 2
        assert assistant["verification_report"]["status"] == "verified"
        assert assistant["verification_report"]["provenance"] == "user"


def test_permission_failure_is_closed():
    call_python = ToolCall(call_id="a", name="python", arguments='{"code":"print(42)"}')
    _, run = asyncio.run(execute(call_python, (PYTHON,), ToolContext(Settings(tool_permissions=()))))
    assert run.error_code == "unavailable"


@pytest.mark.skipif(os.getenv("BARNUM_TEST_DOCKER") != "1", reason="requires the local pinned Docker Desktop runtime")
def test_docker_runtime_and_limits(monkeypatch):
    monkeypatch.setenv("CORE_PYTHON","docker")
    async def check():
        assert await sandbox.availability() is None
        code = """
import os
import socket
from pathlib import Path

assert os.getuid() == 65534
assert not Path('/var/run/docker.sock').exists()
assert not Path('/mnt/c/Users').exists()
assert not Path('/run/desktop/mnt/host/c/Users').exists()
assert not any(name in os.environ for name in ['WORKBENCH_PROVIDER_API_KEY', 'DOCKER_HOST', 'USERPROFILE'])
assert Path('/sys/fs/cgroup/memory.max').read_text().strip() == '134217728'
assert Path('/sys/fs/cgroup/pids.max').read_text().strip() == '32'
assert Path('/sys/fs/cgroup/cpu.max').read_text().split() == ['100000', '100000']
assert [name for _, name in socket.if_nameindex()] == ['lo']
try:
    Path('/etc/barnum-test').write_text('test')
except OSError:
    pass
else:
    raise AssertionError('root filesystem is writable')
Path('safe.txt').write_text('result')
Path('link.txt').symlink_to('/etc/passwd')
print('x' * 5000)
"""
        result = await sandbox.run_python({"candidate.py": code}, "candidate.py", ["safe.txt", "link.txt"])
        assert result.exit_code == 0, result.stderr
        assert result.truncated
        assert result.artifacts == {"safe.txt": "result"}
        assert result.omitted_artifacts == ["link.txt"]
        assert (await python_checks("def square(x): return x*x",
                                    "from candidate import square\ndef test_four(): assert square(4) == 16", {}))[0]
        assert not (await python_checks("import os; os._exit(0)", "import candidate\nassert False", {}))[0]
        assert not (await python_checks("pass", "def uncalled():\n    assert False", {}))[0]
        with pytest.raises(ToolFailure, match="simple filenames"):
            await sandbox.run_python({"../other.py": "pass"}, "../other.py", [])
        from uuid import UUID

        fixed_id = UUID("ab9a480a-01bf-4260-84cc-e08982285a8d")
        monkeypatch.setattr(sandbox, "uuid4", lambda: fixed_id)
        job = asyncio.create_task(sandbox.run_python({"candidate.py": "while True: pass"}, "candidate.py", []))
        await asyncio.sleep(1.2)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as config:
            status, names, _ = await sandbox._invoke(config, "ps", "-a", "--filter", "name=barnum-python-" + fixed_id.hex,
                                                      "--format", "{{.Names}}")
            assert status == 0 and not names.strip()

    asyncio.run(check())



def test_defaults_fill_only_missing_saved_preferences(tmp_path):
    import sqlite3

    path = tmp_path / "preferences.sqlite"
    store = Store(path)
    store.initialize(ProviderConfig())
    assert store.settings().verification == "auto"
    assert store.settings().tool_permissions == ("sandbox_python", "web_search", "web_read")
    assert store.settings().auto_verify
    with sqlite3.connect(path) as db:
        db.execute("UPDATE preferences SET document = ? WHERE name = 'settings'",
                   (json.dumps({"reasoning": "high", "verification": "off",
                                "tool_permissions": [], "auto_verify": False}),))
    saved = store.settings()
    assert saved.reasoning == "high"
    assert saved.verification == "off"
    assert not saved.tool_permissions and not saved.auto_verify
    with sqlite3.connect(path) as db:
        db.execute("UPDATE preferences SET document = ? WHERE name = 'settings'",
                   (json.dumps({"temperature": 0.3}),))
    saved = store.settings()
    assert saved.temperature == 0.3
    assert saved.verification == "auto" and saved.auto_verify
    assert saved.tool_permissions == ("sandbox_python", "web_search", "web_read")


def test_conceptual_and_no_execution_requests_do_not_probe_python(monkeypatch):
    from dataclasses import replace

    async def fail_if_called():
        raise AssertionError("Runtime probe must only run on a relevant request")

    registry = ToolRegistry(replace(tool, availability=fail_if_called) if tool.name == "python" else tool
                            for tool in REGISTRY.tools.values())
    for text in ("Hello!", "Explain how Python decorators work.", "Write Python code, but don't run it.",
                 "What is a hash table?", "Write a poem about a python."):
        selection = asyncio.run(select_tools(text, "default", Settings(tool_permissions=("sandbox_python",)), (), True, registry=registry))
        assert not selection.offered and selection.answer_tool is None


@pytest.mark.parametrize("runtime_ready", [True, False])
def test_default_python_check_and_real_correction_records(tmp_path, monkeypatch, runtime_ready):
    from dataclasses import replace

    async def health():
        return None if runtime_ready else "Python checks are unavailable. Start Docker Desktop."

    candidates = []

    async def fake_run(files, entry, artifacts):
        source = files[entry]
        candidates.append(source)
        first = len(candidates) == 1
        return sandbox.SandboxResult(exit_code=int(first), stdout="" if first else "4\n",
                                     stderr="ValueError: wrong implementation" if first else "",
                                     exception="ValueError: wrong implementation" if first else None,
                                     truncated=False, artifacts={}, omitted_artifacts=[])

    monkeypatch.setattr(sandbox, "run_python", fake_run)
    registry = ToolRegistry(replace(tool, availability=health) if tool.name == "python" else tool
                            for tool in REGISTRY.tools.values())
    requests = []
    fence = chr(96) * 3

    def stream(body):
        assert "tools" not in body
        requests.append(body)
        if len(requests) == 1:
            return completed(answer=f"{fence}python\nraise ValueError('wrong implementation')\n{fence}")
        assert "ValueError" in body["input"][-1]["content"]
        return completed(answer=f"{fence}python\nprint(2 + 2)\n{fence}")

    with TestClient(create_app(tmp_path / "default.sqlite", transport=fake_engine(stream), registry=registry),
                    base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()["id"]
        endpoint = f"/api/conversations/{chat}"
        events = client.post(endpoint + "/generate", json={"content": "Write a Python script that prints 2 plus 2.", "allow_execution": True},
                             headers={"X-Barnum-Tool-Events": "2"})
        final = client.get(endpoint).json()["messages"][-1]
        assert final["status"] == "complete"
        assert final["context"]["policy"]["offered_tools"] == []
        if runtime_ready:
            assert len(requests) == len(candidates) == 2
            assert '"type":"answer_reset"' in events.text
            assert "Correcting the implementation" in events.text and "Retesting" in events.text
            assert "raise ValueError" not in final["content"]
            assert final["verification_report"]["status"] == "partially_verified"
            assert final["verification_report"]["provenance"] == "none"
            assert json.loads(final["tool_runs"][-1]["output"])["stdout"] == "4\n"
        else:
            assert len(requests) == 1 and not candidates and not final["tool_runs"]
            assert final["verification_report"]["status"] == "untested"
            assert "Start Docker Desktop" in final["verification_report"]["detail"]


def test_omitted_tool_preferences_do_not_reset_saved_choices(tmp_path):
    with TestClient(create_app(tmp_path / "choices.sqlite"), base_url="http://localhost") as client:
        off = {"verification": "off", "auto_verify": False, "tool_permissions": []}
        assert client.put("/api/settings", json=off).is_success
        saved = client.put("/api/settings", json={"temperature": 0.3}).json()
        assert all(saved[key] == value for key, value in off.items())
        turn = Settings(reasoning="low").inherit_tool_choices(Settings(**saved))
        assert turn.verification == "off" and not turn.auto_verify and not turn.tool_permissions


def test_python_task_selection_skips_incidental_calculator():
    from dataclasses import replace

    async def ready():
        return None

    registry = ToolRegistry(replace(tool, availability=ready) if tool.name == "python" else tool
                            for tool in REGISTRY.tools.values())
    for prompt, prior in [("Python function to compute the sum of squares", ""),
                          ("Now fix the bug", "Write a Python program")]:
        result = asyncio.run(select_tools(prompt, "default", Settings(), (), True, registry=registry, previous=prior))
        assert result.answer_tool.name == "python" and not result.offered
    result = asyncio.run(select_tools("Explain how to calculate the sum of a series", "default",
                                      Settings(), (), True, registry=registry))
    assert not result.offered and not result.answer_tool


def test_live_turn_ignores_old_elapsed_limit(tmp_path):
    # A pre-upgrade client can still post an agent.seconds value.
    old = {"verification": "local", "reasoning": "instant",
           "tool_permissions": [], "agent": {"seconds": 1, "rounds": 4}}
    transport = fake_engine(lambda body: completed(answer="finished"))

    async def slow(request):
        if request.url.path == "/v1/responses" and json.loads(request.content).get("stream"):
            await asyncio.sleep(1.1)
        return await transport.handle_async_request(request)

    with TestClient(create_app(tmp_path / "legacy.sqlite", transport=httpx.MockTransport(slow)),
                    base_url="http://localhost") as client:
        saved = client.put("/api/settings", json=old).json()["agent"]
        assert "seconds" not in saved and saved["rounds"] == 4
        chat = client.post("/api/conversations").json()["id"]
        endpoint = f"/api/conversations/{chat}"
        reply = client.post(endpoint + "/generate", json={
            "content": "Explain arithmetic", "settings": old, "tools": ["calculate"],
        })
        assert reply.status_code == 200
        msg = client.get(endpoint).json()["messages"][-1]
        assert msg["context"]["policy"]["offered_tools"]
        assert msg["status"] == "complete" and msg["content"] == "finished"
        assert msg["metrics"]["total_ms"]["value"] > 1000


def ready_registry():
    from dataclasses import replace

    async def ready():
        return None

    return ToolRegistry(replace(tool, availability=ready) if tool.name == "python" else tool
                        for tool in REGISTRY.tools.values())


def run_fixture(tmp_path, generation, **payload):
    with TestClient(create_app(tmp_path / "checks.sqlite", transport=fake_engine(generation),
                               registry=ready_registry()), base_url="http://localhost") as client:
        endpoint = "/api/conversations/" + client.post("/api/conversations").json()["id"]
        reply = client.post(endpoint + "/generate", json={
            "content": "Implement a Python function f. Include 1 unittest test.",
            "settings": {"verification": "local"}, "allow_execution": True, **payload,
        })
        assert reply.status_code == 200
        return client.get(endpoint).json()["messages"][-1]


def test_local_automatic_checks_execute_embedded_suite_and_repair(tmp_path, monkeypatch):
    import re
    attempts = []
    calls = []
    fence = chr(96) * 3

    def model(body):
        assert "tools" not in body
        attempts.append(body)
        fix = len(attempts) == 2
        if fix:
            assert body["reasoning"]["effort"] == "none"
            assert "AssertionError" in body["input"][-1]["content"]
            assert json.dumps(body).count("def f()") == 1
        return completed(answer=f"{fence}python\ndef f(): return {int(fix)}\ndef test_one(): assert f() == 1\n{fence}")

    async def run(files, entry, artifacts):
        calls.append(entry)
        failed = entry == "barnum_check.py" and "return 0" in files["candidate.py"]
        ok = entry == "barnum_check.py" and not failed
        marker = re.search(r"print\('(barnum-tests-[a-f0-9]+)'\)", files[entry])[1] if ok else ""
        return sandbox.SandboxResult(exit_code=int(failed), stdout=marker, stderr="AssertionError" if failed else "",
                                     truncated=False, artifacts={}, omitted_artifacts=[])

    monkeypatch.setattr(sandbox, "run_python", run)
    result = run_fixture(tmp_path, model)
    assert calls == ["candidate.py", "barnum_check.py"] * 2
    assert result["tool_runs"][0]["ok"]
    assert json.loads(result["tool_runs"][0]["output"])["verification"]["status"] == "failed"
    assert result["verification_report"]["provenance"] == "model"
    assert result["verification_report"]["status"] == "partially_verified"
    assert result["verification_report"]["attempt"] == 2
    assert result["metrics"]["verification_ms"]["value"] > 0
    assert "return 1" in result["content"] and "return 0" not in result["content"]


@pytest.mark.parametrize("problem", ["unexpected", "empty", "malformed", "timeout", "repeat", "provider"])
def test_last_complete_candidate_survives_incomplete_repair(tmp_path, monkeypatch, problem):
    fence = chr(96) * 3
    draft = f"{fence}python\ndef f(): return 42\n{fence}"
    count = 0

    def model(body):
        nonlocal count
        count += 1
        if count == 1 or problem == "repeat":
            return completed(answer=draft)
        if problem == "provider":
            return httpx.Response(503)
        if problem == "unexpected":
            return completed(call("python", '{"code":"pass"}', "not_allowed"))
        return completed(answer=f"{fence}python\npartial" if problem == "malformed" else "")

    async def run(files, entry, artifacts):
        if problem == "timeout":
            raise ToolFailure("timeout", "Python exceeded the 18s sandbox execution limit.")
        return sandbox.SandboxResult(exit_code=0, stdout="", stderr="", truncated=False,
                                     artifacts={}, omitted_artifacts=[])

    monkeypatch.setattr(sandbox, "run_python", run)
    result = run_fixture(tmp_path, model)
    assert result["status"] == "complete" and result["content"] == draft
    assert count == (1 if problem == "timeout" else 2)
    assert result["verification_report"]["status"] == ("untested" if problem == "timeout" else "failed")
    if problem == "timeout":
        assert "18s" in result["verification_report"]["detail"]


def test_two_round_native_limit_delivers_candidate_on_unsolicited_tool(tmp_path, monkeypatch):
    source = "def f(): return 42"
    requests = []

    def model(body):
        requests.append(body)
        if len(requests) == 1:
            return completed(call("python", json.dumps({"code": source}), "one"))
        assert body["tool_choice"] == "none" and "tools" not in body
        return completed(call("python", '{"code":"pass"}', "not_allowed"))

    async def run(files, entry, artifacts):
        assert files["candidate.py"] == source
        return sandbox.SandboxResult(exit_code=0, stdout="", stderr="", truncated=False,
                                     artifacts={}, omitted_artifacts=[])

    monkeypatch.setattr(sandbox, "run_python", run)
    result = run_fixture(tmp_path, model, tools=["python"],
                         settings={"verification": "local", "agent": {"rounds": 2}})
    assert result["status"] == "complete" and source in result["content"]
    assert len(result["inference_rounds"]) == 2 and len(result["tool_runs"]) == 1
    assert result["inference_rounds"][-1]["finish_reason"] == "unexpected_tool_call"
    assert result["verification_report"]["status"] == "untested"


def test_probe_and_bad_arguments_never_initialize_sandbox(monkeypatch):
    async def prohibited(*args):
        pytest.fail("Should not execute")

    monkeypatch.setattr(sandbox, "run_python", prohibited)
    for raw, hint in [
        ({"code": "placeholder = True"}, "already available"),
        ({"code": 'print("hello")'}, "already available"),
        ({"code": 42}, "code:"),
        ({"code": "pass", "artifacts": "a.py"}, "artifacts:"),
        ({"code": "x" * 40001}, "40000"),
    ]:
        ctx = ToolContext(Settings())
        _, run = asyncio.run(execute(ToolCall(name="python", arguments=json.dumps(raw), call_id="p"), (PYTHON,), ctx))
        assert not run.ok and hint in run.output
        assert not ctx.verification_attempts and not ctx.verification


@pytest.mark.skipif(os.getenv("BARNUM_TEST_DOCKER") != "1", reason="requires pinned Docker runtime")
def test_sandbox_module_persistence_tests_and_correction():
    async def check():
        ctx = ToolContext(Settings(), request="Implement a Python module and include 1 test.")
        for i in [0, 1]:
            module = f"def f(): return {i}\ndef test_one(): assert f() == 1\n#" + "a" * 11739
            script = f"from pathlib import Path\nPath('scheduler.py').write_text({module!r})"
            output, run = await execute(ToolCall(name="python", arguments=json.dumps({"code": script}),
                                                 call_id=f"test{i}"), (PYTHON,), ctx)
            assert run.ok and "def f()" not in output.output
            assert ctx.state["python_files"]["scheduler.py"] == module
            assert ctx.verification.candidate == module
            assert ctx.verification.status == ("partially_verified" if i else "failed")
        assert ctx.verification_attempts == 2
        _, run = await execute(ToolCall(name="python", call_id="read",
                                        arguments=json.dumps({"code": "import scheduler\nprint(scheduler.f())"})),
                               (PYTHON,), ctx)
        assert run.ok and json.loads(run.output)["stdout"] == "1\n"
        assert ctx.verification_attempts == 2
        ok, detail = await python_checks("def test_one(): pass", None, {}, minimum=2)
        assert not ok and "At least 2" in detail

    asyncio.run(check())


def test_terminal_message_without_text_delta_is_retained(tmp_path):
    def model(body):
        return completed({"type": "message", "role": "assistant", "status": "completed",
                          "content": [{"type": "output_text", "text": "Terminal text."}]})

    msg = run_fixture(tmp_path, model, content="Explain this.", settings={"verification": "off"})
    assert msg["content"] == "Terminal text."


def test_explicit_runtime_deadline_returns_untested_draft(tmp_path, monkeypatch):
    from backend.contracts import Generate
    from backend.harness import Harness
    from backend.providers import PolyStrataProvider

    async def slow(*args):
        await asyncio.sleep(2)

    async def check():
        store = Store(tmp_path / "deadline.sqlite")
        config = ProviderConfig()
        store.initialize(config)
        chat = store.create()
        harness = Harness(store, timeout=.15, registry=ready_registry())
        fence = chr(96) * 3
        draft = f"{fence}python\ndef f(): return 42\n{fence}"

        async def connected():
            return False

        async with httpx.AsyncClient(transport=fake_engine(lambda body: completed(answer=draft))) as client:
            job = await harness.start(chat.id, Generate(content="Write a Python function f."),
                                      PolyStrataProvider(client, config), config, connected)
            await asyncio.wait_for(job.task, 1.5)
        msg = store.conversation(chat.id).messages[-1]
        assert msg.status == "complete" and msg.content == draft
        assert msg.finish_reason == "timeout" and "0.15s" in msg.error
        assert msg.verification_report.status == "untested"
        assert msg.tool_runs[-1].status == "cancelled" and not harness.busy

    monkeypatch.setattr(sandbox, "run_python", slow)
    asyncio.run(check())


def test_conservative_budget_when_tool_usage_omitted(tmp_path):
    requests = []

    def model(body):
        requests.append(body)
        if len(requests) == 1:
            packet = {"type": "response.completed",
                      "response": {"output": [call("calculate", '{"expression":"2+3"}', "c")]}}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(packet)}\n\n")
        assert body["tool_choice"] == "none"
        return completed(answer="5")

    result = run_fixture(tmp_path, model, content="Please calculate the requested value.",
                         tools=["calculate"], settings={"max_tokens": 2048, "output": "fixed", "verification": "auto"})
    assert result["content"] == "5"
    assert len(requests) == 2
    assert sum(r["max_output_tokens"] for r in requests) <= 2048


def test_large_repair_is_atomic_and_retested(tmp_path, monkeypatch):
    from backend.agent import apply_corrections
    fence = chr(96) * 3
    code = ("# documentation\n" * 360) + "def f():\n    return 0\ndef test_one(): assert f() == 1"
    draft = f"{fence}python\n{code}\n{fence}\nHow to use it."
    edits = "<<<<<<< SEARCH\n    return 0\n=======\n    return 1\n>>>>>>> REPLACE"
    assert apply_corrections(draft, edits + "\n" + edits) is None
    assert apply_corrections(draft, edits[:-5]) is None
    assert apply_corrections(draft, edits.replace("return 0", "not present")) is None
    assert apply_corrections(draft, edits.replace("    return 0", "# documentation")) is None

    requests = []

    def model(body):
        requests.append(body)
        if len(requests) == 1:
            return completed(answer=draft)
        assert "<<<<<<< SEARCH" in body["input"][-1]["content"]
        assert json.dumps(body).count("def f()") == 1
        return completed(answer=edits)

    async def execute(files, entry, artifacts):
        import re
        failure = "return 0" in files["candidate.py"]
        marker = re.search(r"print\('(barnum-tests-[a-f0-9]+)'\)", files[entry]) if entry == "barnum_check.py" else None
        return sandbox.SandboxResult(exit_code=int(failure), stdout=marker[1] if marker else "",
                                     stderr="AssertionError" if failure else "", truncated=False,
                                     artifacts={}, omitted_artifacts=[])

    monkeypatch.setattr(sandbox, "run_python", execute)
    msg = run_fixture(tmp_path, model)
    assert len(requests) == 2 and len(msg["tool_runs"]) == 2
    assert msg["content"] == draft.replace("return 0","return 1")
    assert msg["tool_runs"][0]["inputs"]["code"] == code
    assert msg["verification_report"]["status"] == "partially_verified"
    assert msg["verification_report"]["candidate"] == code.replace("return 0", "return 1")


@pytest.mark.skipif(not sandbox.wasi_installed(), reason="requires bundled WASI")
def test_independent_checks_clarify_failure_in_wasi(tmp_path):
    from backend.challenges import CASES
    prompt, checks = CASES["intervals"]
    calls = []
    def model(body):
        assert "tools" not in body
        calls.append(body)
        if len(calls)==1:
            code="def gaps(start,end,blocked): return []"
        else:
            assert "overlap, reversal" in body["input"][-1]["content"]
            code="""def gaps(start,end,blocked):
    out=[]
    for a,b in sorted(blocked):
        if a>=b or b<=start or a>=end: continue
        if a>start: out.append((start,a))
        start=max(start,b)
    if start<end: out.append((start,end))
    return out"""
        return completed(answer=chr(96)*3+"python\n"+code+"\n"+chr(96)*3)
    msg=run_fixture(tmp_path,model,content=prompt,verification_tests=checks,settings={"verification":"auto"})
    assert msg["verification_report"]["status"]=="verified",msg.get("verification_report")
    assert not msg["has_artifact"] and len(calls)==2
    assert "sorted(blocked)" in msg["content"] and "return []" not in msg["content"]


def test_local_remainder_parser():
    from backend.builtin_tools import match_calculation
    assert match_calculation("What is the remainder of 51 divided by 5?")==({"expression":"(51)%5"},False)
    assert match_calculation("Give the remainder of secrets() modulo 19") is None


@pytest.mark.skipif(not sandbox.wasi_installed(),reason="requires bundled WASI")
def test_failed_repeat_uses_one_alternate_edit_with_real_checks(tmp_path):
    calls=[]
    code="def negative(x):\n    return x"
    draft=chr(96)*3+"python\n"+code+"\n"+chr(96)*3
    def model(body):
        calls.append(body)
        if len(calls)<3:
            return completed(answer=draft)
        assert "already tested" in body["input"][-1]["content"]
        assert "assert negative(3)==-3" in body["input"][-1]["content"]
        assert json.dumps(body).count("def negative(x)")==1
        return completed(answer="<<<<<<< SEARCH\n    return x\n=======\n    return -x\n>>>>>>> REPLACE")
    msg=run_fixture(tmp_path,model,content="Implement a Python function negative(x) to return -x. "+
                    "Include one code block. Accept positive, zero or negative integers without mutating the input. "+
                    "It will be imported into a larger codebase. Use only the standard library. "+
                    "The supplied examples exercise negative inputs as well as positive values.",
                    verification_tests="from candidate import negative\ndef test_sign(): assert negative(3)==-3 and negative(-8)==8",
                    settings={"verification":"auto","max_tokens":2400})
    assert len(calls)==3 and len(msg["tool_runs"])==2
    assert msg["verification_report"]["status"]=="verified" and "return -x" in msg["content"]


def test_an_announcement_is_not_accepted_as_the_answer(tmp_path):
    from backend.agent import announces
    assert announces("It is real \u2014 let me check the notes.") and announces("I'll look that up first.")
    assert not announces("The total is 5. Let me know if you need more.") and not announces("5")
    bodies = []

    def model(body):
        bodies.append(body)
        if len(bodies) == 1:
            item = call("calculate", '{"expression":"2+3"}', "c")
            packet = {"type": "response.completed", "response": {
                "output": [item], "usage": {"input_tokens": 90, "output_tokens": 3100,
                                            "output_tokens_details": {"reasoning_tokens": 3000}}}}
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=
                                  'data: {"type":"response.output_text.delta","delta":"I\'ll add them first."}\n\n'
                                  f"data: {json.dumps(packet)}\n\n")
        return completed(answer="I'll add them now." if len(bodies) == 2 else "The total is 5.")

    result = run_fixture(tmp_path, model, content="Please calculate the requested value.", tools=["calculate"],
                         settings={"max_tokens": 7000, "output": "fixed", "verification": "auto"})
    assert result["content"] == "The total is 5." and len(bodies) == 3
    assert "complete final answer" in json.dumps(bodies[2]["input"])
