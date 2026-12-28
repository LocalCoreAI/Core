import asyncio
import json

import httpx

from backend.contracts import ProviderConfig, Settings
from benchmarks.engine_sweep import ARMS, launch_args
from benchmarks.performance_audit import RecordingProvider, direct


def test_performance_audit_records_exact_response_request_and_terminal_timing():
    wire = []

    def handle(request):
        wire.append(json.loads(request.content))
        events = [
            {"type": "response.reasoning_text.delta", "delta": "checking"},
            {"type": "response.output_text.delta", "delta": "OK"},
            {"type": "response.completed", "response": {"id": "resp_test", "usage": {
                "input_tokens": 12, "output_tokens": 3, "output_tokens_details": {"reasoning_tokens": 1},
            }}, "timings": {"predicted_per_second": 52.0, "draft_n": 2, "draft_n_accepted": 1}},
        ]
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              text="".join("data: " + json.dumps(event) + "\n\n" for event in events))

    async def request_once():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            provider = RecordingProvider(client, ProviderConfig())
            result = await direct(provider, {"turns": ["Reply OK."], "expected": "OK"},
                                  Settings(model="test", reasoning="low", seed=123, max_tokens=128))
        return result, provider.requests[0]

    result, recorded = asyncio.run(request_once())
    assert recorded["payload"] == wire[0]
    assert wire[0]["seed"] == 123
    assert wire[0]["reasoning"] == {"effort": "low"}
    assert recorded["terminal"]["timings"]["predicted_per_second"] == 52.0
    assert 0 <= recorded["first_generated_ms"] <= recorded["first_answer_ms"]
    assert result["correct"] is True
    assert result["attempts"][0]["reasoning"] == "checking"


def test_engine_sweep_changes_only_intended_arguments():
    original = ["--model", "original.gguf", "--threads", "15", "--max-context", "8192", "--kv-whole"]
    assert launch_args(original, ARMS["stock"]) == original
    adjusted = launch_args(original, ARMS["threads-8"])
    assert adjusted == ["--model", "original.gguf", "--max-context", "8192", "--kv-whole", "--threads", "8"]
    assert original[2:4] == ["--threads", "15"]

