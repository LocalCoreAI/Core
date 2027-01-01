"""Core runs a model file itself, with a stand-in for llama.cpp. No model is loaded."""
import asyncio
import hashlib
import io
from pathlib import Path
import struct
import sys
import time
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import managed, own_engine
from backend.app import create_app
from backend.contracts import AppError, ProviderConfig

FAKE = Path(__file__).parent / "fixtures/fake_llama.py"


def gguf(path, **values):
    def words(text):
        return struct.pack("<Q", len(text.encode())) + text.encode()
    raw = b"GGUF" + struct.pack("<IQQ", 3, 0, len(values) + 1)
    for name, value in values.items():
        raw += words(name.replace("__", "."))
        if isinstance(value, bool):
            raw += struct.pack("<I?", 7, value)
        elif isinstance(value, int):
            raw += struct.pack("<II", 4, value)
        elif isinstance(value, list):
            raw += struct.pack("<IIQ", 9, 8, len(value)) + b"".join(words(v) for v in value)
        else:
            raw += struct.pack("<I", 8) + words(value)
    raw += words("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 10**12)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def model(path, longest=131072):
    return gguf(path, general__architecture="demo", general__tags=["a", "b"], demo__context_length=longest)


def projector(path, sees=True):
    return gguf(path, general__architecture="clip", clip__has_vision_encoder=sees)


@pytest.fixture
def pc(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / own_engine.PROGRAM
    exe.parent.mkdir()
    exe.write_bytes(b"")
    real = own_engine.FileEngine.command
    monkeypatch.setattr(own_engine.FileEngine, "command", lambda self, exe, file: [sys.executable, str(FAKE), *real(self, exe, file)[1:]])
    monkeypatch.setattr(own_engine.shutil, "which", lambda name: None)
    monkeypatch.delenv("CORE_MANAGED", raising=False)
    monkeypatch.setenv("LLAMA_ARG_CTX_SIZE", "1")
    data = tmp_path / "data"
    data.mkdir()

    def client():
        app = create_app(data / "x.sqlite", manager=managed.Manager(data, tmp_path / "none", int))
        return TestClient(app, base_url="http://localhost")
    return client, exe, data


def until(client, state):
    for _ in range(200):
        found = client.get("/api/health").json()["engine"]
        if found == state:
            return
        time.sleep(.05)
    raise AssertionError(found)


def test_a_model_file_says_what_it_is(tmp_path):
    about = own_engine.facts(model(tmp_path / "a.gguf", 4096))
    assert about["general.architecture"] == "demo" and own_engine.longest(about) == 4096
    for raw in (b"", b"GGUF", b"PK\3\4 something else", b"GGUF" + struct.pack("<IQQ", 3, 0, 5) + b"\xff" * 40):
        (tmp_path / "b.gguf").write_bytes(raw)
        with pytest.raises(ValueError):
            own_engine.facts(tmp_path / "b.gguf")


def test_wrong_files_are_refused_in_plain_words(tmp_path):
    first = model(tmp_path / "big-00001-of-00002.gguf")
    with pytest.raises(AppError, match="big-00002-of-00002.gguf is missing"):
        own_engine.checked_model(str(first))
    second = model(tmp_path / "big-00002-of-00002.gguf")
    assert own_engine.checked_model(str(second)) == first       # any part will do
    with pytest.raises(AppError, match="only the part that sees"):
        own_engine.checked_model(str(projector(tmp_path / "mmproj.gguf")))
    for path in ("relative.gguf", str(tmp_path / "missing.gguf"), str(FAKE)):
        with pytest.raises(AppError):
            own_engine.checked_model(path)
    with pytest.raises(AppError, match=own_engine.PROGRAM.replace(".", r"\.")):
        own_engine.checked_program(sys.executable)      # Core starts nothing but llama.cpp here


def test_the_part_that_sees_is_found_next_to_the_model(tmp_path):
    file = model(tmp_path / "m/model.gguf")
    assert own_engine.eyes(file) is None
    projector(tmp_path / "m/audio/x-vision.gguf")
    projector(tmp_path / "m/mmproj-sound.gguf", sees=False)
    assert own_engine.eyes(file) is None
    one = projector(tmp_path / "m/vision/demo-vision-F16.gguf")
    assert own_engine.eyes(file) == one
    projector(tmp_path / "m/mmproj-other.gguf")
    assert own_engine.eyes(file) is None        # two: a wrong guess would keep the model from starting


def test_core_runs_the_chosen_file_and_starts_it_again(pc):
    start, exe, data = pc
    file = model(data.parent / "models/Demo-Q4.gguf")
    with start() as client:
        # Without llama.cpp the choice is only remembered.
        kept = client.put("/api/engine/file", json={"model": str(file)}).json()
        assert not kept["active"] and kept["model"] == str(file) and kept["program"] == ""
        assert client.get("/api/provider").json()["kind"] == "polystrata"
        used = client.put("/api/engine/file", json={"program": str(exe)}).json()
        assert used["active"] and used["size"] == file.stat().st_size
        until(client, "ready")
        status = client.get("/api/provider/status").json()
        only, = status["models"]
        assert only["id"] == "Demo-Q4" and only["context"] == 32768 and only["capabilities"]["native_tools"]
        assert only["capabilities"]["native_prompt_count"] and not only["capabilities"]["images"]
        assert status["engine_context"] == 32768 and status["context_choices"] == [8192, 16384, 32768, 65536, 131072]
        manager = client.app.state.vision.manager
        key = manager.engine.key
        log = (data / "engine.log").read_text()
        assert key not in log and "--fit-target 1024" in log and "--host 127.0.0.1" in log
        seen = httpx.get(manager.engine.url[:-3] + "/sent", headers={"Authorization": "Bearer " + key}).json()
        assert "LLAMA_ARG_CTX_SIZE" not in seen["env"]
        # Another size loads the same file again and is kept.
        changed = client.put("/api/provider/context", json={"tokens": 65536})
        assert changed.status_code == 200 and changed.json()["provider"]["engine_context"] == 65536
        process = manager.engine.process
    assert process.returncode is not None
    with start() as client:
        until(client, "ready")
        assert client.get("/api/provider/status").json()["engine_context"] == 65536
        client.put("/api/provider", json={"kind": "openai", "base_url": "http://127.0.0.1:9/v1"})
        assert client.get("/api/health").json()["engine"] == "external" and not client.get("/api/engine/file").json()["active"]


def test_a_chat_runs_on_the_file(pc):
    start, exe, data = pc
    own_engine.save(data, own_engine.Choice(model=str(model(data / "Demo.gguf")), program=str(exe)))
    with start() as client:
        client.put("/api/engine/file", json={})
        until(client, "ready")
        chat = client.post("/api/conversations").json()["id"]
        settings = client.get("/api/settings").json()
        reply = client.post(f"/api/conversations/{chat}/generate", json={"mode": "send", "content": "Hi", "settings": settings})
        assert reply.status_code == 200 and "Hello from the file." in reply.text
        manager = client.app.state.vision.manager
        sent = httpx.get(manager.engine.url[:-3] + "/sent", headers={"Authorization": "Bearer " + manager.engine.key}).json()["sent"]
        assert any(path.endswith("/input_tokens") for path, _ in sent)


def test_failures_say_what_to_do(pc):
    start, exe, data = pc
    with start() as client:
        client.put("/api/engine/file", json={"model": str(model(data / "too-old.gguf")), "program": str(exe)})
        until(client, "failed")
        assert "too old for this model" in client.get("/api/provider/status").json()["detail"]
        client.put("/api/engine/file", json={"model": str(model(data / "too-big.gguf"))})
        until(client, "ready")
        refused = client.put("/api/provider/context", json={"tokens": 65536})
        assert refused.status_code == 502 and "Previous profile restored" in refused.json()["detail"]
        assert client.get("/api/provider/status").json()["engine_context"] == 32768
        assert own_engine.load(data).context == 32768


def test_a_wrong_part_for_images_does_not_stop_the_model(pc):
    start, exe, data = pc
    file = model(data / "m/Demo.gguf")
    projector(data / "m/mmproj-wrong.gguf")
    with start() as client:
        client.put("/api/engine/file", json={"model": str(file), "program": str(exe)})
        until(client, "ready")
        status = client.get("/api/provider/status").json()
        assert "without images" in status["detail"] and not status["models"][0]["capabilities"]["images"]


def test_the_download_is_checked_before_it_is_used(tmp_path, monkeypatch):
    def archive(*names):
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as out:
            for name in names:
                out.writestr(name, "x")
        return box.getvalue()
    monkeypatch.setattr(own_engine, "offline", lambda: False)
    good = archive("build/" + own_engine.PROGRAM, "build/ggml.dll")

    def get(raw, expected):
        monkeypatch.setattr(own_engine, "SHA256", hashlib.sha256(expected).hexdigest())

        async def run():
            getter = own_engine.Getter(tmp_path, httpx.MockTransport(lambda request: httpx.Response(200, content=raw)))
            await getter.fetch()
            return getter.detail
        return asyncio.run(run())
    folder = tmp_path / "llama.cpp"
    assert "checksum" in get(b"changed", good) and not list(folder.iterdir())
    assert "checksum" in get(archive("readme.txt"), archive("readme.txt")) and not list(folder.iterdir())
    assert get(good, good) == "" and own_engine.program(tmp_path, own_engine.Choice()) == folder / own_engine.RELEASE / own_engine.PROGRAM
    assert get(archive("../../" + own_engine.PROGRAM), archive("../../" + own_engine.PROGRAM)) == ""
    assert sorted(path.name for path in tmp_path.iterdir()) == ["llama.cpp"]      # nothing lands outside


def test_the_address_of_a_file_needs_the_engine(tmp_path):
    manager = managed.Manager(tmp_path, tmp_path, int)
    manager.state, manager.engine = "loading", own_engine.FileEngine(tmp_path, own_engine.Choice())
    with pytest.raises(AppError):
        manager.route(None, own_engine.OWN, None)
    assert manager.route(None, ProviderConfig(), None) is None      # PolyStrata never gets this key
    manager.state = "ready"
    config, key = manager.route(None, own_engine.OWN, lambda _, config, key: (config, key))
    assert (config.kind, config.base_url, key) == ("openai", manager.engine.url, manager.engine.key)
