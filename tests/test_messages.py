import asyncio
import json
import httpx
import pytest
from backend.contracts import PromptMessage, ProviderConfig, Settings
from backend.providers import make_provider, ProviderError


@pytest.mark.parametrize("reason", ["end_turn", "max_tokens", "tool_use", None])
def test_messages(reason):
    def handler(req):
        assert req.headers["x-api-key"] == "test" and "authorization" not in req.headers
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data":[{"id":"demo"}]})
        assert req.url.path == "/v1/messages"
        body = json.loads(req.content)
        assert body["system"] == "style" and body["messages"] == [{"role":"user","content":"hello"}]
        if not body.get("stream"):
            return httpx.Response(200, json={"content":[{"type":"text","text":"Title"}]})
        packets = [
            {"type":"message_start","message":{"usage":{"input_tokens":10,"output_tokens":1}}},
            {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"internal"}},
            {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}},
            {"type":"message_delta","usage":{"output_tokens":8},"delta":{"stop_reason":reason}},
            {"type":"message_stop"}
        ]
        return httpx.Response(200,headers={"content-type":"text/event-stream"},
                              text="".join("data: "+json.dumps(p)+"\n\n" for p in packets))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = make_provider(client,ProviderConfig(kind="anthropic"),"test")
            messages = [PromptMessage(role="system",content="style"),PromptMessage(role="user",content="hello")]
            assert not (await provider.list_models())[0].capabilities.native_tools
            assert await provider.summarize_title(messages,"demo") == "Title"
            events = [e async for e in provider.stream(messages,Settings(model="demo"))]
            assert [e.type for e in events] == ["metrics","reasoning","answer","metrics","finished"]
            assert events[2].text == "Hi" and events[3].metrics["output_tokens"].value == 8
            assert events[-1].finish_reason == ("length" if reason=="max_tokens" else "stop")
    if reason in ("tool_use",None):
        with pytest.raises(ProviderError):
            asyncio.run(run())
    else:
        asyncio.run(run())
