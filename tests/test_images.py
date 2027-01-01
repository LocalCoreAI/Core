"""Pictures: upload, what the engine receives, limits, clean-up and the optional reader."""
import json
import struct
import zlib
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from test_agent import completed

import backend.vision as vision
from backend.app import create_app
from backend.contracts import AppError, ImageRef, Settings
from backend.images import IMAGE_TOKENS, READER_TOKENS, inspect
from backend.store import Store


def png(width=64, height=32):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\x20" * width * 3) * height)) + chunk(b"IEND", b""))


def engine(seen, images=True):
    def respond(request):
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"service": "strata", "images": images})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen4", "context_length": 8192}]})
        if path == "/v1/messages/count_tokens":
            assert "base64" not in request.content.decode(), "pictures are counted by size, not sent for counting"
            return httpx.Response(200, json={"input_tokens": 450})
        if path == "/metrics" or not request.content:
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        if not body.get("stream"):
            return httpx.Response(200, json={"output": []})
        seen.append(body)
        return completed(answer="A grey card.")
    return httpx.MockTransport(respond)


def client_for(tmp_path, seen, images=True):
    return TestClient(create_app(tmp_path / "images.sqlite", transport=engine(seen, images)), base_url="http://localhost")


def upload(client, data=None):
    reply = client.post("/api/images", params={"name": "card.png"}, content=data or png())
    assert reply.status_code == 201, reply.text
    return reply.json()


def ask(client, chat, **payload):
    return client.post(f"/api/conversations/{chat}/generate", json={"content": "What is this?", "settings": {}, **payload})


@pytest.mark.parametrize("mode", ["off", "auto"])
def test_a_picture_reaches_the_engine_and_stays_in_the_chat(tmp_path, mode):
    seen = []
    with client_for(tmp_path, seen) as client:
        assert client.get("/api/provider/status").json()["models"][0]["capabilities"]["images"] is True
        image = upload(client)
        assert (image["width"], image["height"]) == (64, 32)
        shown = client.get(f"/api/images/{image['id']}")
        assert shown.content == png() and shown.headers["content-type"] == "image/png"
        chat = client.post("/api/conversations").json()["id"]
        assert ask(client, chat, images=[image["id"]], settings={"verification": mode}).status_code == 200
        parts = [item for item in seen[-1]["input"] if item.get("role") == "user"][-1]["content"]
        assert parts[0]["type"] == "input_image" and parts[0]["image_url"].startswith("data:image/png;base64,")
        assert parts[1] == {"type": "input_text", "text": parts[1]["text"]} and "What is this?" in parts[1]["text"]
        # The next question still has the picture, and the saved chat names it without its data.
        assert ask(client, chat, content="And its colour?", settings={"verification": mode}).status_code == 200
        assert sum("input_image" in json.dumps(item) for item in seen[-1]["input"]) == 1
        saved = client.get(f"/api/conversations/{chat}").json()["messages"]
        assert saved[0]["images"][0]["id"] == image["id"] and "base64" not in json.dumps(saved)


def test_a_model_without_eyes_says_so_and_can_continue_the_chat(tmp_path):
    seen = []
    with client_for(tmp_path, seen) as client:
        chat, image = client.post("/api/conversations").json()["id"], upload(client)
        ask(client, chat, images=[image["id"]])
    with client_for(tmp_path, seen, images=False) as client:
        refused = ask(client, chat, images=[image["id"]])
        assert refused.status_code == 422 and "cannot see images" in refused.json()["detail"]
        assert ask(client, chat, content="Thanks").status_code == 200
        text = json.dumps(seen[-1]["input"])
        assert "input_image" not in text and "not visible to you" in text


def test_only_real_pictures_are_accepted(tmp_path):
    with client_for(tmp_path, []) as client:
        for data in (b"<svg/>", b"GIF89a" + b"\0" * 40, b"\xff\xd8\xff\xe0\0\0" + b"\0" * 30):
            assert client.post("/api/images", content=data).status_code == 422
        assert client.post("/api/images", content=b"\0" * 12_000_001).status_code == 413
        assert client.get(f"/api/images/{uuid4()}").status_code == 404
        chat = client.post("/api/conversations").json()["id"]
        assert ask(client, chat, images=[str(uuid4())]).status_code == 422
        assert ask(client, chat, images=[upload(client)["id"]] * 9).status_code == 422
    jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08\x00\x20\x00\x40" + b"\0" * 20
    assert inspect(jpeg) == ("image/jpeg", 64, 32)
    with pytest.raises(AppError):
        inspect(b"")


def test_pictures_cost_context_by_size():
    def cost(w, h):
        return IMAGE_TOKENS(ImageRef(id=str(uuid4()), name="a", width=w, height=h))
    assert 300 < cost(927, 370) < 400 and cost(4000, 4000) == READER_TOKENS + 8


def test_unused_pictures_go_when_a_chat_is_deleted(tmp_path):
    seen = []
    with client_for(tmp_path, seen) as client:
        kept, gone, draft = upload(client), upload(client), upload(client)
        chats = [client.post("/api/conversations").json()["id"] for _ in range(2)]
        ask(client, chats[0], images=[kept["id"]])
        ask(client, chats[1], images=[gone["id"]])
        store = Store(tmp_path / "images.sqlite")
        with store.connection() as db:
            db.execute("UPDATE images SET created=datetime('now','-3 days') WHERE id<>?", (draft["id"],))
        assert client.delete(f"/api/conversations/{chats[1]}").is_success
        found = [client.get(f"/api/images/{item['id']}").status_code for item in (kept, gone, draft)]
        assert found == [200, 404, 200]


def test_the_answer_limit_follows_the_context_unless_it_is_set():
    assert Settings().sized_for(32768).max_tokens == 16384
    assert Settings().sized_for(400_000).max_tokens == 32768
    # A number someone chose earlier stays. The old default does not count as a choice.
    assert Settings.model_validate({"max_tokens": 1200}).sized_for(32768).max_tokens == 1200
    assert Settings.model_validate({"max_tokens": 2048}).sized_for(32768).max_tokens == 16384
    assert Settings(output="fixed", max_tokens=2048).sized_for(32768).max_tokens == 2048


def test_the_engine_gets_a_reader_only_when_every_part_is_there(tmp_path, monkeypatch):
    model = tmp_path / "models/qwen/model.gguf"
    profile = {"arch": "qwen4exp", "args": ["--model", str(model)]}
    reader = tmp_path / "strata-vision.exe"
    monkeypatch.setattr(vision, "READER", reader)
    monkeypatch.setattr(vision, "SIZE", 4)
    assert vision.section(profile) is None
    reader.write_bytes(b"x")
    path = vision.projector(profile)
    assert path == tmp_path / "models/qwen4-vision" / vision.NAME and vision.section(profile) is None
    path.parent.mkdir(parents=True)
    path.write_bytes(b"part")
    found = vision.section(profile)
    assert found["mmproj"] == str(path) and found["gpu"] is False
    # The reader for the graphics card needs its program and the engine's AMD libraries. The other one stays as the way back.
    fast, engine = reader.with_name("strata-vision-hip.exe"), tmp_path / "engine/strata-poly.exe"
    monkeypatch.setattr(vision, "GPU_READER", fast)
    fast.write_bytes(b"x")
    card = {**profile, "backend": "hip", "exe": str(engine)}
    assert vision.section(card)["gpu"] is False
    (engine.parent / "rocm/bin").mkdir(parents=True)
    (engine.parent / "rocm/bin/hipblas.dll").write_bytes(b"x")
    found = vision.section(card)
    assert found["gpu"] is True and found["exe"] == str(fast) and found["cpu_exe"] == str(reader) and vision.section({**card, "backend": "cuda"})["gpu"] is False
    monkeypatch.setattr(vision, "graphics", lambda: 8.)
    assert vision.section(card)["elastic"] is True, "on a small card it takes graphics memory only while there are pictures"
    monkeypatch.setattr(vision, "graphics", lambda: 15.9)
    assert "elastic" not in vision.section(card), "a large card has room for both"
    assert vision.section({**profile, "vision": {}, "arch": "other"}) is None
    assert vision.section({**profile, "vision": {"exe": "own"}}) is None, "a profile's own reader is left alone"


@pytest.mark.parametrize("body, state", [(b"good", "ready"), (b"evil", "missing"), (b"go", "missing"), (b"too long", "missing")])
def test_a_download_counts_only_when_it_matches(tmp_path, monkeypatch, body, state):
    import asyncio
    import hashlib
    from types import SimpleNamespace
    reader = tmp_path / "strata-vision.exe"
    reader.write_bytes(b"x")
    config = tmp_path / "profile.json"
    config.write_text(json.dumps({"arch": "qwen4exp", "args": ["--model", str(tmp_path / "models/q/m.gguf")]}))
    monkeypatch.setattr(vision, "READER", reader)
    monkeypatch.setattr(vision, "SIZE", 4)
    monkeypatch.setattr(vision, "SHA256", hashlib.sha256(b"good").hexdigest())
    monkeypatch.setattr(vision, "offline", lambda: False)
    real = httpx.AsyncClient
    monkeypatch.setattr(vision.httpx, "AsyncClient", lambda **options: real(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)), **options))

    async def run():
        installer = vision.Installer(SimpleNamespace(engine=SimpleNamespace(profile=config)))
        assert installer.status().state == "missing"
        installer.start()
        await installer.task
        return installer.status()
    result = asyncio.run(run())
    folder = tmp_path / "models/qwen4-vision"
    assert result.state == state and bool(result.detail) == (state == "missing")
    assert [p.name for p in folder.iterdir()] == ([vision.NAME] if state == "ready" else [])
    monkeypatch.setattr(vision, "offline", lambda: True)
    if state == "missing":
        with pytest.raises(AppError):
            vision.Installer(SimpleNamespace(engine=SimpleNamespace(profile=config))).start()
