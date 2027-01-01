"""Models on the internet: sign-in, keys, and what each service is sent and answers."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
from time import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend import cloud, network
from backend.app import create_app
from backend.contracts import PromptMessage, ProviderConfig, Settings
from backend.providers import ProviderError, ToolReasoning
from backend.tool_registry import ToolCall, ToolOutput, ToolSpec
from backend.vault import Vault

RSA = json.loads((Path(__file__).parent/"fixtures/test_rsa_key.json").read_text())
N, D = int(RSA["n"], 16), int(RSA["d"], 16)
TOOL = ToolSpec(name="look", description="Looks", parameters={"type": "object", "properties": {}})
SAID = [PromptMessage(role="system", content="Be kind."), PromptMessage(role="user", content="Hi")]
CLAUDE, OPENAI, GEMINI = (next(s.base_url for s in cloud.SERVICES if s.id == name) for name in ("anthropic", "openai", "gemini"))


@pytest.fixture(autouse=True)
def online(monkeypatch):
    monkeypatch.setitem(network.state, "mode", "local-first")


def b64(raw):
    return base64.urlsafe_b64encode(raw if isinstance(raw, bytes) else json.dumps(raw).encode()).decode().rstrip("=")


def id_token(**claims):
    body = b64({"alg": "RS256", "kid": "k"}) + "." + b64(claims)
    digest = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(body.encode()).digest()
    padded = b"\x00\x01" + b"\xff" * (256 - len(digest) - 3) + b"\x00" + digest
    return body + "." + b64(pow(int.from_bytes(padded), D, N).to_bytes(256))


KEYS = [{"kid": "k", "kty": "RSA", "n": b64(N.to_bytes(256)), "e": b64(b"\x01\x00\x01")}]


def stream(*packets):
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="".join(f"data: {json.dumps(p)}\n\n" for p in packets))


def run(tmp_path, respond, check, **config):
    async def main():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            made = cloud.Cloud(Vault(tmp_path))
            made.vault.update(keys={config["base_url"]: "sk-test"})
            return await check(made.provider(client, ProviderConfig(kind="cloud", **config)))
    return asyncio.run(main())


async def collect(provider, items, model, tools=(TOOL,), **settings):
    events = [event async for event in provider.stream_with_tools(items, Settings(model=model, **settings), tools, allow_calls=True)]
    return "".join(e.text or "" for e in events if e.type == "answer"), events[-1], events


def test_keys_are_encrypted_and_never_shown(tmp_path):
    made = cloud.Cloud(Vault(tmp_path))
    made.save_key(OPENAI, " sk-very-secret \n")
    raw = (tmp_path/"cloud.bin").read_bytes()
    import os
    assert os.name != "nt" or b"very-secret" not in raw
    assert Vault(tmp_path).read()["keys"] == {OPENAI: "sk-very-secret"}
    assert "very-secret" not in json.dumps(made.listing())
    assert "very-secret" not in repr(cloud.Key(base_url=OPENAI, key="sk-very-secret"))
    made.save_key(OPENAI, "")
    assert not any(row["saved"] for row in made.listing()["services"])
    (tmp_path/"cloud.bin").write_bytes(b"damaged")
    assert Vault(tmp_path).read() == {}


@pytest.mark.parametrize("kind,url", [("cloud", "http://api.openai.com/v1"), ("cloud", "https://me:pw@x.com/v1"), ("cloud", "https://x.com/v1?key=1"),
                                      ("chatgpt", "https://evil.example/v1"), ("openai", "https://api.openai.com/v1")])
def test_addresses_that_could_leak_are_refused(kind, url):
    with pytest.raises(ValidationError):
        ProviderConfig(kind=kind, base_url=url)


def test_a_key_goes_only_to_its_own_service(tmp_path):
    made = cloud.Cloud(Vault(tmp_path))
    made.save_key(OPENAI, "sk-mine")
    assert made.provider(None, ProviderConfig(kind="cloud", base_url=OPENAI)).headers == {"Authorization": "Bearer sk-mine"}
    assert made.provider(None, ProviderConfig(kind="cloud", base_url="https://api.openai.com.evil.example/v1")).headers == {}


def test_offline_mode_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setitem(network.state, "mode", "offline")
    sent = []
    with pytest.raises(ProviderError, match="offline"):
        run(tmp_path, lambda request: sent.append(request), lambda p: p.list_models(), base_url=OPENAI)
    assert not sent


def test_openai_tool_round(tmp_path):
    sent = []
    thought = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "abc"}

    def respond(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": n, "created": i} for i, n in enumerate(("gpt-4", "gpt-5", "gpt-5-search", "text-embedding-3", "gpt-image-1", "o3"))]})
        sent.append(json.loads(request.content))
        return stream({"type": "response.output_text.delta", "delta": "Let me look."}, {"type": "response.completed", "response": {"usage": {"input_tokens": 9, "output_tokens": 3}, "output": [
            thought, {"type": "message", "content": [{"type": "output_text", "text": "Let me look."}]},
            {"type": "function_call", "id": "fc", "status": "completed", "call_id": "c1", "name": "look", "arguments": "{}"}]}})

    async def check(provider):
        models = await provider.list_models()
        assert [(m.id, m.context) for m in models] == [("o3", 128000), ("gpt-5", 128000), ("gpt-4", 8192)]
        text, end, _ = await collect(provider, SAID, "gpt-5", reasoning="high")
        assert text == "Let me look." and end.finish_reason == "tool_calls"
        await collect(provider, [*SAID, *end.replay, ToolOutput(call_id="c1", output="A cat"), PromptMessage(role="system", content="Now answer.")], "gpt-5")
    run(tmp_path, respond, check, base_url=OPENAI)
    first, second = sent
    assert first["instructions"] == "Be kind." and first["store"] is False and first["reasoning"] == {"effort": "high"} and "temperature" not in first
    assert second["input"][1] == {"type": "reasoning", "summary": [], "encrypted_content": "abc"}
    assert [item.get("type") or item["role"] for item in second["input"]] == ["user", "reasoning", "assistant", "function_call", "function_call_output", "developer"]


def test_claude_tool_round_returns_its_thoughts(tmp_path):
    sent = []

    def respond(request):
        if request.url.path == "/v1/models":
            yes = {"supported": True}
            return httpx.Response(200, json={"data": [{"id": "claude-x", "max_input_tokens": 1000000, "max_tokens": 900,
                                                       "capabilities": {"image_input": yes, "effort": yes, "thinking": {"types": {"adaptive": yes}}}}]})
        assert request.headers["x-api-key"] == "sk-test"
        body = json.loads(request.content)
        sent.append(body)
        if len(sent) == 2:
            return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "messages.1: a `thinking` block is bound to a different conversation"}})
        return stream({"type": "message_start", "message": {"usage": {"input_tokens": 5, "cache_read_input_tokens": 95}}},
                      {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
                      {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Hm."}},
                      {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}},
                      {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1", "name": "look", "input": {}}},
                      {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
                      {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}}, {"type": "message_stop"})

    async def check(provider):
        model, = await provider.list_models()
        assert model.context == 1000000 and model.capabilities.images and "high" in model.capabilities.reasoning
        _, end, events = await collect(provider, SAID, "claude-x", reasoning="low", max_tokens=4000)
        used = next(e.metrics for e in events if e.type == "metrics")
        assert used["input_tokens"].value == 100 and used["cached_tokens"].value == 95
        assert end.finish_reason == "tool_calls" and [type(i) for i in end.replay] == [ToolReasoning, ToolCall]
        await collect(provider, [*SAID, *end.replay, ToolOutput(call_id="t1", output="A cat")], "claude-x")
    run(tmp_path, respond, check, base_url=CLAUDE)
    first, second, third = sent
    assert first["max_tokens"] == 900 and first["output_config"] == {"effort": "low"} and first["thinking"]["type"] == "adaptive" and first["system"][0]["text"] == "Be kind."
    assert second["messages"][1]["content"][0] == {"type": "thinking", "thinking": "Hm.", "signature": "sig"}
    assert second["messages"][2]["content"][0]["type"] == "tool_result"
    assert [b["type"] for b in third["messages"][1]["content"]] == ["tool_use"]      # once more without the thoughts


def test_gemini_gets_its_signature_back(tmp_path):
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return stream({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "g1", "function": {"name": "look", "arguments": "{}"},
                                                             "extra_content": {"google": {"thought_signature": "S"}}}]}, "finish_reason": "tool_calls"}]})

    async def check(provider):
        _, end, _ = await collect(provider, SAID, "gemini-3")
        await collect(provider, [*SAID, *end.replay, ToolOutput(call_id="g1", output="A cat"), ToolCall(call_id="old", name="look", arguments="{}"), ToolOutput(call_id="old", output="x")], "gemini-3")
    run(tmp_path, respond, check, base_url=GEMINI)
    calls = [call for m in sent[1]["messages"] for call in m.get("tool_calls", ())]
    assert calls[0]["extra_content"] == {"google": {"thought_signature": "S"}} and "extra_content" in calls[1]
    assert "temperature" not in sent[0]


@pytest.mark.parametrize("status,body,words", [
    (401, {"error": {"message": "Incorrect API key provided: sk-abc"}}, "does not accept"), (429, {"error": {"code": "insufficient_quota"}}, "no credit"),
    (429, {}, "too many requests"), (400, {"error": {"message": "Bad thing"}}, "Bad thing"), (500, "oops", "busy"),
    (403, {"error": {"code": "subscription_sharing_user_not_eligible"}}, "cannot be used in other apps")])
def test_failures_are_explained_without_the_key(tmp_path, status, body, words):
    with pytest.raises(ProviderError, match=words) as found:
        run(tmp_path, lambda _: httpx.Response(status, json=body), lambda p: collect(p, SAID, "gpt-5"), base_url=OPENAI)
    assert "sk-" not in str(found.value)


class OpenAI:
    """The sign-in pages, as the documentation describes them."""
    def __init__(self):
        self.asked, self.fail, self.claims, self.scope = [], None, {}, cloud.SCOPE

    def __call__(self, request):
        path = request.url.path
        if path.endswith("openid-configuration"):
            return httpx.Response(200, json={"jwks_uri": cloud.ISSUER + "/jwks", "revocation_endpoint": cloud.ISSUER + "/revoke"})
        if path == "/jwks":
            return httpx.Response(200, json={"keys": KEYS})
        if path == "/v1/models":
            self.asked.append(request.headers["authorization"])
            return httpx.Response(200, json={"models": [{"slug": "gpt-a", "visibility": "list"}, {"slug": "hidden", "visibility": "hide"}]})
        form = {key: value[0] for key, value in parse_qs(request.content.decode()).items()}
        self.asked.append(form)
        if path == "/revoke":
            return httpx.Response(200)
        if self.fail:
            return httpx.Response(400, json={"error": self.fail})
        claims = {"iss": cloud.ISSUER, "aud": "issued", "exp": time() + 99, "nonce": self.nonce, "email": "a@b.c", **self.claims}
        return httpx.Response(200, json={"access_token": f"access{len(self.asked)}", "refresh_token": f"refresh{len(self.asked)}", "expires_in": 3600, "id_token": id_token(**claims), "scope": self.scope})


def sign_in(tmp_path, site, after=None, answer=None):
    async def main():
        async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as client:
            made = cloud.Cloud(Vault(tmp_path))
            url = await made.account.begin(client)
            asked = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
            site.nonce, site.url = asked["nonce"], asked
            async with httpx.AsyncClient(trust_env=False) as browser:
                wrong = await browser.get(asked["redirect_uri"], params={"code": "x", "state": "guess"})
                assert wrong.status_code == 404 and made.account.status()["state"] == "waiting"
                done = await browser.get(asked["redirect_uri"], params=answer or {"code": "the-code", "state": asked["state"], "client_id": "issued"} if answer is None else {**answer, "state": asked["state"]})
                assert done.status_code == 200 and "go back to Core" in done.text
            await made.account.task
            return await after(made, client) if after else made.account.status()
    return asyncio.run(main())


def test_chatgpt_sign_in_use_renewal_and_sign_out(tmp_path):
    site = OpenAI()

    async def after(made, client):
        assert made.account.status()["state"] == "ready" and made.account.status()["account"] == "a@b.c"
        form = site.asked[0]
        assert form["client_id"] == "issued" and form["resource"] == cloud.RESOURCE
        assert b64(hashlib.sha256(form["code_verifier"].encode()).digest()) == site.url["code_challenge"]
        provider = made.provider(client, cloud.PLAN)
        assert [m.id for m in await provider.list_models()] == ["gpt-a"] and site.asked[-1] == "Bearer access1"
        made.account.keep(until=0)
        await asyncio.gather(*(provider.list_models() for _ in range(3)))
        renewals = [a for a in site.asked if isinstance(a, dict) and a["grant_type"] == "refresh_token"]
        assert len(renewals) == 1 and renewals[0]["refresh_token"] == "refresh1"      # it works only once
        body = provider.generation_parameters(Settings(model="gpt-a", reasoning="low"))
        assert body == {"reasoning": {"effort": "low"}}
        host = made.account.saved()["host"]
        await made.account.leave(client)
        assert site.asked[-1]["token"].startswith("refresh") and made.account.status()["state"] == "out"
        assert made.account.saved() == {"host": host, "client": "issued"}
        with pytest.raises(ProviderError, match="Sign in"):
            await provider.list_models()
        again = parse_qs(urlsplit(await made.account.begin(client)).query)
        assert again["client_id"] == ["issued"] and again["ext_agent_host_id"] == [host]
        await made.account.cancel()
    sign_in(tmp_path, site, after)
    assert site.url["client_id"] == "dynamic_agent_client" and site.url["redirect_uri"].startswith("http://127.0.0.1:")


@pytest.mark.parametrize("claims,scope", [({"nonce": "other"}, None), ({"aud": "someone"}, None), ({"iss": "https://evil.example"}, None), ({"exp": 5}, None), ({}, "openid")])
def test_a_wrong_token_signs_nobody_in(tmp_path, claims, scope):
    site = OpenAI()
    site.claims, site.scope = claims, scope or cloud.SCOPE
    status = sign_in(tmp_path, site)
    assert status["state"] == "out" and status["detail"]


def test_a_forged_signature_is_refused():
    token = id_token(sub="me")
    assert cloud.signed(token, KEYS) == {"sub": "me"}
    head, body, mark = token.split(".")
    for bad in (f"{head}.{b64({'sub': 'you'})}.{mark}", f"{b64({'alg': 'none', 'kid': 'k'})}.{body}.", f"{head}.{body}.{b64(bytes(256))}"):
        with pytest.raises(ValueError):
            cloud.signed(bad, KEYS)


def test_cancelled_sign_in_and_ended_sign_in(tmp_path):
    assert "cancelled" in sign_in(tmp_path, OpenAI(), answer={"error": "access_denied"})["detail"]
    site = OpenAI()

    async def after(made, client):
        made.account.keep(until=0)
        site.fail = "invalid_grant"
        with pytest.raises(ProviderError, match="has ended"):
            await made.provider(client, cloud.PLAN).list_models()
        assert made.account.status()["state"] == "out"
    sign_in(tmp_path, site, after)


def test_app_switches_there_and_back(tmp_path):
    def respond(request):
        if request.url.host == "api.openai.com":
            return httpx.Response(200, json={"data": [{"id": "gpt-5"}]})
        return httpx.Response(503)
    with TestClient(create_app(tmp_path/"core.sqlite3", transport=httpx.MockTransport(respond)), base_url="http://127.0.0.1") as client:
        before = client.get("/api/provider").json()
        assert client.put("/api/cloud/key", json={"base_url": "http://x.com", "key": "k"}).status_code == 422
        assert client.put("/api/cloud/key", json={"base_url": OPENAI, "key": "sk-1"}).json()["services"][0]["saved"]
        assert client.put("/api/provider", json={"kind": "cloud", "base_url": OPENAI}).status_code == 200
        assert [m["id"] for m in client.get("/api/provider/status").json()["models"]] == ["gpt-5"]
        assert client.get("/api/cloud").json()["local"] == before


def test_pilot_never_shows_the_screen_to_a_service():
    from types import SimpleNamespace

    from backend.contracts import AppError
    from backend.pilot import Pilot
    asked = []
    flight = SimpleNamespace(store=SimpleNamespace(provider=lambda: cloud.PLAN), provider_for=asked.append)
    with pytest.raises(AppError, match="on this PC"):
        asyncio.run(Pilot.model(flight))
    assert not asked


def answered(tmp_path, response):
    class Site(OpenAI):
        def __call__(self, request):
            if request.url.path == "/v1/responses":
                self.body = json.loads(request.content)
                return response
            return super().__call__(request)
    site = Site()

    async def ask(made, client):
        return await collect(made.provider(client, cloud.PLAN), SAID, "gpt-a", tools=())
    return sign_in(tmp_path, site, ask), site


@pytest.mark.parametrize("headers", [{}, {"content-type": "application/octet-stream"}, {"content-type": "text/event-stream; charset=utf-8"}])
def test_the_plan_may_stream_without_saying_so(tmp_path, headers):
    packets = {"type": "response.created"}, {"type": "response.output_text.delta", "delta": "Hi"}, {"type": "response.completed", "response": {"output": []}}
    text = "".join(f"event: {p['type']}\ndata: {json.dumps(p)}\n\n" for p in packets)
    (said, last, _), site = answered(tmp_path, httpx.Response(200, headers=headers, content=text.encode()))
    assert said == "Hi" and last.finish_reason == "stop"
    assert site.body["stream"] is True and site.body["store"] is False and not {"max_output_tokens", "temperature", "top_p"} & set(site.body)


@pytest.mark.parametrize("response,words", [
    (httpx.Response(200, json={"error": {"message": "Model is resting"}}), "Model is resting"),
    (httpx.Response(200, json={"detail": "Not today"}), "Not today"),
    (httpx.Response(200, html="<p>Hello</p>"), "sent text/html"),
    (httpx.Response(200), "sent nothing"),
    (httpx.Response(403, json={"detail": "Region"}), "It said: Region"),
    (httpx.Response(503, json={"error": {"code": "subscription_sharing_usage_unavailable"}}), "check your ChatGPT plan")])
def test_an_answer_without_a_stream_is_explained(tmp_path, response, words):
    with pytest.raises(ProviderError, match=words):
        answered(tmp_path, response)
