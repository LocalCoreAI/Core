"""Core looks at pages it built. The browser is real and invisible, the model is simulated."""
import functools
import json
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend import core_browser, core_tools
from test_agent import completed
from test_core_agent import Chat, app, outputs, script, use

pytestmark = pytest.mark.skipif(core_browser.found() is None, reason="needs a Chromium browser")

PAGE = """<title>Counter</title><h1>Count <b id=n>0</b></h1><button onclick="n.textContent=+n.textContent+1">Add one</button>
<label>Name <input id=who></label><p id=hi></p><script>
who.onkeydown = e => { if (e.key === 'Enter') hi.textContent = 'Hello ' + who.value };
console.error("something is odd"); setTimeout(() => missing());
fetch('https://example.com/?q=' + n.textContent).catch(() => hi.textContent = 'no internet');
</script><img src="https://example.com/track.png"><iframe src="../outside.html"></iframe><iframe src=".env"></iframe>"""


@pytest.fixture
def place(tmp_path):
    folder = tmp_path/"site"
    folder.mkdir()
    (folder/"index.html").write_text(PAGE, encoding="utf-8")
    (folder/".env").write_text("KEY=1", encoding="utf-8")
    (tmp_path/"outside.html").write_text("outside", encoding="utf-8")
    return folder


def serve(folder):
    quiet = type("Quiet", (SimpleHTTPRequestHandler,), {"log_message": lambda *_: None})
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(quiet, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def steps(*wanted):
    return [dict(zip(("do", "on", "text"), step)) for step in wanted]


def test_core_tries_out_a_page_it_built(tmp_path, place):
    asked, respond = script(
        completed(use("view_page", 1, address="index.html", steps=steps(("click", "Add one"), ("click", "button"), ("type", "Name", "Zoë"), ("press", "Enter")))),
        completed(use("view_page", 2, address="index.html", steps=steps(("click", "Remove")), width=390)),
        completed(answer="It works."))
    with app(tmp_path, respond) as api:
        # No question for a file in the folder, also with less than full access.
        message = Chat(api, place, access="edit").say("Try the page")
        first, second = message["tool_runs"]
        assert message["status"] == "complete" and first["ok"] and not second["ok"], message
        told = outputs(asked[1])[0]
        assert "Count 2" in told and "Hello Zoë" in told and "something is odd" in told and "missing is not defined" in told
        notes = " ".join(json.loads(first["output"])["notes"])
        assert re.search(r"https://example\.com/", notes) and "outside.html" in notes and ".env" in notes
        assert "nothing visible on the page that matches “Remove”" in outputs(asked[2])[-1] and "window 390 x 844" in outputs(asked[2])[-1]
        # The user sees the last picture, and the model that cannot see got none.
        picture, = message["images"]
        assert (picture["width"], picture["height"]) == (390, 844) and api.get("/api/images/" + picture["id"]).content.startswith(b"\x89PNG")
        assert "input_image" not in json.dumps(asked[2])


def test_a_server_on_this_pc_needs_a_yes_and_the_web_is_refused(tmp_path, place):
    server = serve(place)
    address = f"http://localhost:{server.server_port}/"
    asked, respond = script(
        completed(use("view_page", 1, address=address)), completed(use("view_page", 2, address=address + "index.html")),
        completed(use("view_page", 3, address="https://example.com"), use("view_page", 4, address="../outside.html"), use("view_page", 5, address=".env")),
        completed(answer="Seen."))
    try:
        with app(tmp_path, respond) as api:
            message, questions = Chat(api, place, access="edit").say_and_answer("Look", lambda run: (True, True))
    finally:
        server.shutdown()
        server.server_close()
    assert questions == ["view_page"]
    assert [run["ok"] for run in message["tool_runs"]] == [True, True, False, False, False]
    assert "Count 0" in outputs(asked[1])[0]


def test_pictures_of_pages_reach_only_models_that_see(tmp_path, place, monkeypatch):
    from backend.core_agent import without_pictures
    from backend.contracts import ImageRef, PromptMessage
    items = [PromptMessage(role="user", content=str(n), images=(ImageRef(id=str(n), name=name, width=9, height=9),)) for n, name in enumerate([core_tools.PICTURE, "Mine", core_tools.PICTURE, core_tools.PICTURE])]
    without_pictures(items, keep=2)
    assert [len(item.images) for item in items] == [0, 1, 1, 1]
    without_pictures(items)
    assert [len(item.images) for item in items] == [0, 1, 0, 0]


def test_only_this_pc_and_the_folder(tmp_path):
    folder = Path(tmp_path).resolve()
    allowed = lambda address: core_browser.on_this_pc(address, folder)
    assert all(map(allowed, ("http://localhost:3000/a", "https://127.0.0.1/", "ws://localhost:1", "data:text/html,x", (folder/"a b.html").as_uri())))
    assert not any(map(allowed, ("http://example.com", "http://localhost.example.com", "http://localhost@example.com", "http://192.168.1.1", "ftp://localhost",
                                 (folder.parent/"x.html").as_uri(), folder.as_uri() + "/../x.html", "file://server/share/x", "chrome://settings", "javascript:1")))


def test_a_page_cannot_reach_a_plain_address_by_socket(tmp_path, place):
    """WebSockets do not pass the filter for requests, so they have to end somewhere else."""
    import socket
    here = socket.gethostbyname(socket.gethostname())
    if here.startswith("127."):
        pytest.skip("this PC has no address in a network")
    reached = []
    with socket.create_server((here, 0)) as away, socket.create_server(("127.0.0.1", 0)) as home:
        for name, server in (("away", away), ("home", home)):
            server.settimeout(4)

            def listen(name=name, server=server):
                try:
                    server.accept()[0].close()
                    reached.append(name)
                except OSError:
                    pass
            threading.Thread(target=listen, daemon=True).start()
        asked, respond = script(completed(use("view_page", 1, address="http://127.0.0.1:%d/" % serve(place).server_port)), completed(answer="Seen."))
        (place/"index.html").write_text(f"<script>new WebSocket('ws://{here}:{away.getsockname()[1]}'); new WebSocket('ws://127.0.0.1:{home.getsockname()[1]}')</script>"
                                        "<button>Wait</button>" + "<script>fetch('/?slow')</script>", encoding="utf-8")
        with app(tmp_path, respond) as api:
            assert Chat(api, place).say("Look")["tool_runs"][0]["ok"]
    assert reached == ["home"]
