"""Pictures and videos. The programs that make them are simulated."""
import base64
import json
import os
import time

from fastapi.testclient import TestClient
import httpx
import pytest

from backend import create, network
from backend.app import create_app
from backend.contracts import AppError
from backend.providers import ProviderEvent
from test_workbench import Fake

PNG = create.blank()
MP4 = b"\0\0\0\x20ftypisom" + b"x" * 500


class Programs:
    """ComfyUI, Stable Diffusion WebUI and OpenAI, as far as Core uses them."""
    def __init__(self):
        self.graphs, self.posts, self.outputs = [], [], {"9": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}
        self.checkpoints, self.models, self.status, self.webui, self.openai = ["sdxl_base.safetensors"], [], {"status_str": "success", "completed": True}, False, []

    def __call__(self, request):
        url, path = request.url, request.url.path
        if url.host == "api.openai.com":
            assert request.headers["authorization"] == "Bearer sk-test"
            if path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": i} for i in ("gpt-5", "gpt-image-2.5-flare", "gpt-image-2.6-flare", "gpt-image-1")]})
            self.openai.append(json.loads(request.content))
            return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}]})
        if url.port == 7860:
            if not self.webui:
                raise httpx.ConnectError("closed")
            if path.endswith("sd-models"):
                return httpx.Response(200, json=[{"title": "dream.safetensors [abc]", "model_name": "dream"}])
            self.posts.append(("webui", json.loads(request.content)))
            return httpx.Response(200, json={"images": [base64.b64encode(PNG).decode()]})
        if url.port != 8188 or self.checkpoints is None:
            raise httpx.ConnectError("closed")
        if path == "/object_info":
            def options(field, names):
                return {"input": {"required": {field: [names]}}}
            of = lambda *words: [m for m in self.models if any(w in m for w in words)]
            return httpx.Response(200, json={"KSampler": {}, "CheckpointLoaderSimple": options("ckpt_name", self.checkpoints), "UNETLoader": {"input": {"required": {"unet_name": ["COMBO", {"options": of("turbo", "ti2v")}]}}},
                                             "CLIPLoader": options("clip_name", of("qwen", "umt5")), "VAELoader": options("vae_name", of("ae.", "vae"))})
        if path == "/prompt":
            self.graphs.append(json.loads(request.content)["prompt"])
            return httpx.Response(200, json={"prompt_id": "p1", "number": 1})
        if path == "/history/p1":
            return httpx.Response(200, json={"p1": {"outputs": self.outputs, "status": self.status}} if self.status else {})
        if path == "/view":
            return httpx.Response(200, content=MP4 if url.params["filename"].endswith("mp4") else PNG)
        self.posts.append((path, json.loads(request.content or b"{}")))
        return httpx.Response(200, json={})


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setitem(network.state, "mode", "local-first")
    programs, model = Programs(), Fake()
    made = create_app(tmp_path/"core.sqlite3", transport=httpx.MockTransport(programs), factory=lambda *_: model)
    with TestClient(made, base_url="http://127.0.0.1") as api:
        api.made, api.programs, api.model = made, programs, model
        yield api


def send(api, text, *tools, chat=None):
    chat = chat or api.post("/api/conversations").json()["id"]
    reply = api.post(f"/api/conversations/{chat}/generate", json={"content": text, "tools": list(tools)})
    assert reply.status_code == 200, reply.text
    return chat, api.get("/api/conversations/" + chat).json()["messages"][-1]


def test_a_picture_without_any_chat_model(app):
    app.model.fail = True
    chat, message = send(app, "A red fox in snow, wide", "create_image")
    assert message["status"] == "complete" and message["images"][0]["name"] == "A red fox in snow, wide" and not message["content"]
    graph = app.programs.graphs[0]
    assert graph["6"]["inputs"]["text"] == "A red fox in snow, wide" and (graph["5"]["inputs"]["width"], graph["5"]["inputs"]["height"]) == (1344, 768)
    assert app.get("/api/images/" + message["images"][0]["id"]).content == PNG
    assert ("/free", {"unload_models": True, "free_memory": True}) in app.programs.posts
    app.model.fail = False
    _, later = send(app, "What did you make?", chat=chat)        # a model that cannot see still gets on with the chat
    assert later["status"] == "complete"


def test_a_video_with_its_first_frame(app, monkeypatch):
    app.programs.models = ["wan2.2_ti2v_5B_fp16.safetensors", "umt5_xxl_fp8.safetensors", "wan2.2_vae.safetensors"]
    app.programs.outputs = {"11": {"images": [{"filename": "a.mp4", "subfolder": "", "type": "output"}], "animated": [True]}, "13": {"images": [{"filename": "t.png", "subfolder": "", "type": "temp"}]}}
    _, message = send(app, "Waves at night", "create_video")
    image = message["images"][0]
    assert image["clip"].endswith(".mp4") and (app.made.state.studio.media/image["clip"]).read_bytes() == MP4
    opened = []
    monkeypatch.setattr(create, "show", opened.append)
    assert app.post(f"/api/images/{image['id']}/play").status_code == 204 and opened[0].name == image["clip"]
    studio = app.made.state.studio
    lost = studio.media/("0" * 32 + ".mp4")
    lost.write_bytes(MP4)
    for path in studio.media.iterdir():
        os.utime(path, (1, 1))
    studio.tidy()
    assert not lost.exists() and (studio.media/image["clip"]).exists()


def test_saving_never_overwrites(app, monkeypatch, tmp_path):
    monkeypatch.setattr(create, "pictures", lambda: tmp_path)
    _, message = send(app, "A: fox / ..\\snow", "create_image")
    paths = [app.post(f"/api/images/{message['images'][0]['id']}/save").json()["path"] for _ in range(2)]
    assert len(set(paths)) == 2 and all(p.startswith(str(tmp_path/"Core")) and open(p, "rb").read() == PNG for p in paths)


def test_known_models_and_choice(app):
    app.programs.models = ["z_image_turbo_bf16.safetensors", "qwen_3_4b.safetensors", "ae.safetensors"]
    app.programs.webui = True
    view = app.get("/api/create").json()
    assert [m["id"] for m in view["makers"]] == ["comfy:z-image", "checkpoint:sdxl_base.safetensors", "webui:dream.safetensors [abc]"] and view["image"] == "comfy:z-image" and view["video"] == ""
    app.put("/api/create", json={"maker": "webui:dream.safetensors [abc]"})
    send(app, "A fox", "create_image")
    assert app.programs.posts[-1][1]["override_settings"] == {"sd_model_checkpoint": "dream.safetensors [abc]"}


def test_a_paid_service_is_only_used_after_a_choice(app):
    app.programs.checkpoints = None
    app.made.state.studio.vault.update(keys={create.OPENAI: "sk-test"})
    view = app.get("/api/create").json()
    assert [m["id"] for m in view["makers"]] == ["openai:gpt-image-2.6-flare", "openai:gpt-image-2.5-flare", "openai:gpt-image-1"] and view["image"] == ""
    _, message = send(app, "A fox", "create_image")
    assert message["status"] == "error" and "found nothing" in message["error"] and not app.programs.openai
    app.put("/api/create", json={"maker": "openai:gpt-image-2.6-flare"})
    _, message = send(app, "A fox, tall", "create_image")
    assert message["images"] and app.programs.openai[0]["size"] == "1024x1536"


GRAPH = {"1": create.node("SomeLoader", name="x"), "2": create.node("TextThing", text="old words", clip=["1", 0]), "3": create.node("Guide", conditioning=["2", 0]),
         "4": create.node("TextThing", text="bad", clip=["1", 0]), "5": create.node("Sampler", noise_seed=5, positive=["3", 0], negative=["4", 0]), "6": create.node("SaveImage", images=["5", 0])}


def test_an_own_workflow(app, tmp_path):
    (tmp_path/"my flow.json").write_text(json.dumps(GRAPH))
    view = app.post("/api/create/workflows", json={"path": str(tmp_path/"my flow.json")}).json()
    assert view["image"] == "workflow:my flow"
    send(app, "A fox", "create_image")
    graph = app.programs.graphs[-1]
    assert graph["2"]["inputs"]["text"] == "A fox" and graph["4"]["inputs"]["text"] == "bad" and graph["5"]["inputs"]["noise_seed"] != 5
    assert app.delete("/api/create/workflows", params={"name": "../core"}).status_code == 404
    assert app.delete("/api/create/workflows", params={"name": "my flow"}).json()["workflows"] == []


@pytest.mark.parametrize("graph", [b"[]", b"x", b"{}", json.dumps({"nodes": []}).encode(), json.dumps({"1": create.node("A", x=1)}).encode()])
def test_wrong_workflows_say_why(graph):
    with pytest.raises(AppError):
        create.workflow(graph)


def test_a_mark_wins_over_the_guess():
    graph = {**GRAPH, "7": create.node("X", text="style, %prompt%")}
    done = create.filled(graph, "fox", 1)
    assert done["7"]["inputs"]["text"] == "style, fox" and done["2"]["inputs"]["text"] == "old words" and graph["7"]["inputs"]["text"].endswith("%prompt%")


def test_failures_in_plain_words(app):
    app.programs.outputs, app.programs.status = {}, {"status_str": "error", "completed": False, "messages": [["execution_error", {"exception_message": "Allocation on device"}]]}
    _, message = send(app, "A fox", "create_image")
    assert message["status"] == "error" and "graphics memory" in message["error"]


@pytest.mark.parametrize("text,wants", [("Draw a cat", True), ("make me a logo for my bakery", True), ("create a short video of waves", True), ("What is a cat?", False), ("draw up a contract", False),
                                        ("How do I make bread?", False), ("explain how image formats work", False)])
def test_when_the_model_may_create(text, wants):
    assert bool(create.ASKS.search(text)) is wants
