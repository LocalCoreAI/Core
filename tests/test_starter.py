"""The first model of someone new."""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import network, starter
from backend.app import create_app


@pytest.mark.parametrize("card,memory,first", [(24, 64, "qwen3.8:27b"), (16, 32, "gemma4:12b"), (11.9, 32, "gemma4:12b"), (10, 16, "qwen3.5:9b"), (6, 16, "qwen3.5:4b"), (0, 16, "qwen3.5:2b"), (0, 4, None)])
def test_what_fits(card, memory, first):
    found = [tag for _, tag, *_ in starter.fitting(card, memory)]
    assert (found or [None])[0] == first
    # Weights plus room for a chat must fit on the card.
    assert all(size + 1.9 <= need for need, _, _, size in starter.CHOICES[:-1]) and starter.graphics() >= 0 and starter.installed() > 2**30


def test_ollama_fetches_only_what_core_offers(tmp_path, monkeypatch):
    monkeypatch.setitem(network.state, "mode", "local-first")
    monkeypatch.setattr(starter, "graphics", lambda: 12.0)
    asked, news = [], [{"status": "pulling", "digest": "a", "total": 80, "completed": 80}, {"status": "pulling", "digest": "b", "total": 20}, {"status": "success"}]

    def respond(request):
        if request.url.path != "/api/pull":
            return httpx.Response(503)
        asked.append(json.loads(request.content))
        return httpx.Response(200, text="\n".join(map(json.dumps, news)))
    with TestClient(create_app(tmp_path/"core.sqlite3", transport=httpx.MockTransport(respond)), base_url="http://127.0.0.1") as client:
        def wait():
            for _ in range(100):
                if not (state := client.get("/api/starter").json())["active"]:
                    return state
                time.sleep(.02)
        assert client.get("/api/starter").json()["offers"][0]["tag"] == "gemma4:12b" and not asked
        assert client.post("/api/starter", json={"tag": "evil/model"}).status_code == 422
        client.post("/api/starter", json={"tag": "gemma4:12b"})
        state = wait()
        assert (state["finished"], state["done"], state["total"]) == ("gemma4:12b", 80, 100) and asked == [{"model": "gemma4:12b"}]
        news[:] = [{"error": "no space left"}]
        client.post("/api/starter", json={"tag": "gemma4:12b"})
        assert "no space left" in wait()["detail"]
        monkeypatch.setitem(network.state, "mode", "offline")
        assert client.post("/api/starter", json={"tag": "gemma4:12b"}).status_code == 409
