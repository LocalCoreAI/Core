"""Connectors that a person adds, and plugins with skills."""
import asyncio
import json
from pathlib import Path
import sys
import time
from urllib.parse import parse_qs, urlsplit
import zipfile

from fastapi.testclient import TestClient
import httpx
import pytest

from backend import connectors, network, plugins
from backend.app import create_app
from backend.contracts import AppError, Settings
from backend.tool_registry import ToolCall, ToolContext, execute
from backend.tool_routing import select_tools

NOTES = Path(__file__).parent/"fixtures"/"mcp_notes.py"


@pytest.fixture(autouse=True)
def online(monkeypatch):
    monkeypatch.setitem(network.state, "mode", "local-first")
    monkeypatch.setenv("CORE_SESSION_FOR_TEST", "1")


@pytest.fixture
def app(tmp_path, monkeypatch):
    seen = {}
    made = create_app(tmp_path/"core.sqlite3", transport=httpx.MockTransport(lambda request: seen["serve"](request)))
    with TestClient(made, base_url="http://127.0.0.1") as api:
        api.made, api.seen = made, seen
        yield api


def until(api, state, key=0):
    for _ in range(200):
        item = api.get("/api/connectors").json()[key]
        if item["state"] == state:
            return item
        time.sleep(.05)
    raise AssertionError(item)


def run(api, name, arguments, approve=None, **settings):
    registry = api.made.state.hub.registry
    context = ToolContext(Settings(verification="auto", tool_permissions=("mcp",)), state=dict(approve=approve))
    return api.portal.call(lambda: execute(ToolCall(call_id="1", name=name, arguments=json.dumps(arguments)), tuple(registry.tools.values()), context))


def test_a_local_connector_from_the_usual_json(app):
    text = json.dumps({"mcpServers": {"My Notes": {"command": sys.executable, "args": [str(NOTES)], "env": {"NOTES_KEY": "s3cret"}}}})
    assert app.post("/api/connectors", json={"source": text}).status_code == 200
    item = until(app, "ready")
    assert item["id"] == "my-notes" and item["tools"] == ["search", "Delete", "crash"] and "s3cret" not in json.dumps(item)
    assert "mcp" in app.get("/api/settings").json()["tool_permissions"]
    hub = app.made.state.hub
    assert b"s3cret" not in hub.vault.path.read_bytes() or sys.platform != "win32"
    assert "s3cret" not in json.dumps([i.model_dump() for i in hub.listed()])

    output, done = run(app, "my-notes_search", {"text": "milk"})        # it says it only reads, so nobody is asked
    assert done.ok and output.output == "milk s3cret False"
    asked = []

    async def approve(run):
        asked.append(run.inputs)
        return True
    output, done = run(app, "my-notes_delete_note", {"id": 4}, approve)
    assert asked == [{"id": 4}] and not done.ok and "No such note" in output.output
    assert "\u202e" not in hub.registry.tools["my-notes_delete_note"].description
    _, done = run(app, "my-notes_delete_note", {"id": 4})
    assert done.error_code == "denied"

    output, done = run(app, "my-notes_crash", {}, approve)
    assert not done.ok and "out of paper" in output.output
    assert run(app, "my-notes_search", {"text": "again"})[1].ok         # it starts again by itself

    app.patch("/api/connectors/my-notes", json={"ask": "always"})
    assert run(app, "my-notes_search", {"text": "x"})[1].error_code == "denied"
    wire = hub.servers["my-notes"].wire
    app.patch("/api/connectors/my-notes", json={"enabled": False})
    assert wire.process.returncode is not None and not [n for n in hub.registry.tools if n.startswith("my-notes")]
    app.delete("/api/connectors/my-notes")
    assert app.get("/api/connectors").json() == [] and "my-notes" not in hub.vault.read().get("connectors", {})


def test_tools_reach_thread_only_with_the_grant(app):
    app.post("/api/connectors", json={"source": f'NOTES_KEY=1 "{sys.executable}" "{NOTES}"', "name": "Notes"})
    until(app, "ready")
    registry = app.made.state.hub.registry

    def offered(text, *granted):
        found = app.portal.call(lambda: select_tools(text, None, Settings(verification="auto", tool_permissions=granted), (), True, registry=registry, basics=True))
        return {tool.name for tool in found.offered if tool.permission == "mcp"}
    assert offered("What did I write about milk?", "mcp") == {"notes_search", "notes_delete_note", "notes_crash"}
    assert offered("Search my Notes for the Python parser bug", "mcp")
    assert not offered("What did I write about milk?")
    assert [t.name for t in registry.services("x", reading=True)] == ["notes_search"]


def test_many_tools_are_narrowed_to_the_request(app):
    hub = app.made.state.hub
    server = connectors.Server(connectors.Connector(id="big", name="Big", command=["x"]), hub)
    server.tools = [dict(name=f"tool_{i}", description=f"Handles topic{i} records " + "word " * 30, inputSchema={}) for i in range(60)]
    hub.servers["big"] = server
    hub.refresh()
    assert [t.name for t in hub.offered("show topic42")] == ["big_tool_42"]
    hub.servers.clear()


@pytest.mark.parametrize("source,where", [
    ("https://mcp.linear.app/sse", "Linear"), ("npx -y @modelcontextprotocol/server-github", "github"), (r'"C:\My Tools\notes.exe" --root C:\data', "notes"), ("uvx mcp-server-fetch", "fetch"),
    ('"files": {"command": "npx", "args": ["a", "b"]}', "files")])
def test_what_a_person_pastes(source, where):
    (made, _), = connectors.read(connectors.New(source=source), set())
    assert made.name.casefold() in (where.casefold(), "service") and made.where()
    if "My Tools" in source:
        assert made.command == [r"C:\My Tools\notes.exe", "--root", r"C:\data"]


@pytest.mark.parametrize("source", ["http://example.com/mcp", "https://me:pw@example.com", '{"mcpServers": {', '{"mcpServers": {"a": {"args": []}}}', 'npx "open', "{}"])
def test_bad_sources_are_refused(source):
    with pytest.raises(AppError):
        connectors.read(connectors.New(source=source), set())


class Service:
    """A remote connector that needs a sign-in."""
    def __init__(self, sse=True):
        self.sse, self.asked, self.good = sse, [], {"first"}
        self.challenge = 'Bearer resource_metadata="https://tasks.example/.well-known/oauth-protected-resource/mcp"'

    def __call__(self, request):
        url, path = str(request.url), request.url.path
        if path.startswith("/.well-known/oauth-protected"):
            return httpx.Response(200, json={"authorization_servers": ["https://login.example"], "scopes_supported": ["read"]})
        if url == "https://login.example/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={"issuer": "https://login.example", "authorization_endpoint": "https://login.example/go", "token_endpoint": "https://login.example/token",
                                             "registration_endpoint": "https://login.example/register", "code_challenge_methods_supported": ["S256"]})
        if path == "/register":
            return httpx.Response(201, json={"client_id": "core-1"})
        if path == "/token":
            form = parse_qs(request.content.decode())
            self.asked.append(form)
            token = "first" if form["grant_type"] == ["authorization_code"] else "second"
            return httpx.Response(200, json={"access_token": token, "refresh_token": "r", "expires_in": 3600})
        if request.headers.get("authorization", "").removeprefix("Bearer ") not in self.good:
            return httpx.Response(401, headers={"www-authenticate": self.challenge})
        ask = json.loads(request.content or b"{}")
        if "id" not in ask:
            return httpx.Response(202)
        if ask["method"] == "initialize":
            result = dict(protocolVersion="2025-06-18", capabilities={"tools": {}})
        elif ask["method"] == "tools/list":
            result = dict(tools=[dict(name="list", inputSchema={"type": "object"}, annotations={"readOnlyHint": True})])
        else:
            result = dict(content=[], structuredContent={"open": 3})
        body = dict(jsonrpc="2.0", id=ask["id"], result=result)
        if self.sse:
            return httpx.Response(200, headers={"content-type": "text/event-stream", "mcp-session-id": "abc"},
                                  text='event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\n\ndata: ' + json.dumps(body) + "\n\n")
        return httpx.Response(200, json=body)


def test_a_remote_connector_with_a_sign_in(app):
    service = app.seen["serve"] = Service()
    app.post("/api/connectors", json={"source": "https://tasks.example/mcp"})
    until(app, "sign_in")
    url = app.post("/api/connectors/tasks/sign-in").json()["url"]
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith("https://login.example/go?") and query["scope"] == "read" and query["resource"] == "https://tasks.example/mcp" and query["code_challenge_method"] == "S256"
    assert httpx.get(query["redirect_uri"] + "?code=x&state=wrong", trust_env=False).status_code == 404
    assert until(app, "waiting")
    assert httpx.get(query["redirect_uri"] + "?code=x&state=" + query["state"], trust_env=False).status_code == 200
    until(app, "ready")
    assert service.asked[0]["code_verifier"] and run(app, "tasks_list", {})[0].output == '{"open": 3}'
    service.good = {"second"}        # the first token was withdrawn, so it is renewed once and nobody notices
    assert run(app, "tasks_list", {})[1].ok and service.asked[-1]["grant_type"] == ["refresh_token"]


def test_a_token_and_its_refusal(app):
    app.seen["serve"] = Service(sse=False)
    app.post("/api/connectors", json={"source": "https://tasks.example/mcp", "token": "first"})
    until(app, "ready")
    app.seen["serve"].good = set()
    assert "Sign in" in run(app, "tasks_list", {})[0].output
    app.post("/api/connectors/tasks/retry")
    assert until(app, "sign_in")["detail"] == "The service did not accept the token."


def test_offline_means_nothing_starts(app, monkeypatch):
    monkeypatch.setitem(network.state, "mode", "offline")
    app.post("/api/connectors", json={"source": f'"{sys.executable}" "{NOTES}"', "name": "Notes"})
    time.sleep(.1)
    assert app.made.state.hub.servers["notes"].wire is None and "offline" in app.get("/api/connectors").json()[0]["detail"]


# Plugins

def make(folder, name="Release helper"):
    (folder/".claude-plugin").mkdir(parents=True)
    (folder/".claude-plugin"/"plugin.json").write_text(json.dumps({"name": name, "description": "Helps with releases", "version": "1.2"}))
    (folder/"skills"/"notes").mkdir(parents=True)
    (folder/"skills"/"notes"/"SKILL.md").write_text("---\nname: release-notes\ndescription: >\n  Write release notes.\n  Use for changelogs.\n---\nStart with what users notice. See style.md.", "utf-8")
    (folder/"skills"/"notes"/"style.md").write_text("Short sentences.")
    (folder/".mcp.json").write_text(json.dumps({"mcpServers": {"notes": {"command": sys.executable, "args": ["${CLAUDE_PLUGIN_ROOT}/server.py"]}}}))
    return folder


def test_a_plugin_from_a_folder_and_a_zip(app, tmp_path):
    source = make(tmp_path/"release")
    made, = app.post("/api/plugins", json={"path": str(source)}).json()
    assert (made["name"], made["version"], made["connectors"]) == ("Release helper", "1.2", ["notes"]) and made["skills"][0]["about"] == "Write release notes. Use for changelogs."
    tool = app.made.state.hub.registry.tools["use_skill"]
    assert "- release-notes: Write release notes." in tool.description
    output, _ = run(app, "use_skill", {"skill": "release-notes"})
    assert "what users notice" in output.output and "More files: style.md" in output.output and "description:" not in output.output
    assert run(app, "use_skill", {"skill": "release-notes", "file": "style.md"})[0].output == "Short sentences."
    for bad in ("../../../../core.sqlite3", "../../../../../core.sqlite3", str(tmp_path/"core.sqlite3")):
        assert not run(app, "use_skill", {"skill": "release-notes", "file": bad})[1].ok

    added, = app.post("/api/plugins/release-helper/connectors").json()        # shown first, never started by itself
    assert not added["enabled"] and "server.py" in added["where"] and "release-helper" in added["where"]
    app.patch("/api/plugins/release-helper", json={"enabled": False})
    assert "use_skill" not in app.made.state.hub.registry.tools

    with zipfile.ZipFile(tmp_path/"p.zip", "w") as pack:
        for path in source.rglob("*"):
            pack.write(path, "release-main/" + path.relative_to(source).as_posix())
    assert len(app.post("/api/plugins", json={"path": str(tmp_path/"p.zip")}).json()) == 1
    assert app.delete("/api/plugins/release-helper").json() == []
    assert not [p for p in (tmp_path/"plugins").iterdir()]


@pytest.mark.parametrize("name", ["../evil.md", "C:/evil.md", "a/../../evil.md", "/evil.md"])
def test_unsafe_archives_are_refused(app, tmp_path, name):
    with zipfile.ZipFile(tmp_path/"p.zip", "w") as pack:
        pack.writestr("skills/a/SKILL.md", "Hello")
        pack.writestr(name, "x")
    assert app.post("/api/plugins", json={"path": str(tmp_path/"p.zip")}).status_code == 422
    assert not list(tmp_path.glob("**/evil.md"))


def test_a_skill_written_in_core(app, tmp_path):
    body = {"name": "Weekly report", "about": "How I want my weekly report", "text": "Three bullet points."}
    made, = app.put("/api/skills", json=body).json()
    path = made["skills"][0]["path"]
    assert app.get("/api/skills/my-skills", params={"path": path}).json() == body
    assert app.get("/api/skills/my-skills", params={"path": "../../core.sqlite3"}).status_code == 404
    assert "Three bullet points." in run(app, "use_skill", {"skill": "Weekly report"})[0].output
    assert app.delete("/api/plugins/my-skills", params={"skill": path}).json() == []
    assert app.post("/api/plugins", json={"path": str(tmp_path)}).status_code == 422        # nothing in it
