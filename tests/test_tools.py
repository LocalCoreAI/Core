import asyncio
import json
from decimal import Decimal

import httpx
import pytest

from backend.contracts import AgentLimits, Generate, ProviderConfig, Settings
from backend.harness import Harness
from backend.providers import PolyStrataProvider
from backend.store import Store
from backend.builtin_tools import CALCULATOR
from backend.tool_registry import ToolCall, execute


@pytest.mark.parametrize(("raw", "value"), [
    ('{"expression":"(0.37+0.19)/0.91"}', "8/13"),
    ('{"expression":"2**-3 + -4 % 3"}', "2.125"),
    ('{"expression":"0.1 + .20"}', "0.3"),
    ('{"expression":"1e-9 + 2E-9"}', "0.000000003"),
    ('{"expression":"1e9999999"}', None),
    ('{"expression":"sqrt(9/16)"}', "0.75"),
    ('{"expression":"sqrt(-9)"}', None),
    ('{"expression":"log10(-1)"}', None),
    ('{"expression":"ln(x=1)"}', None),
    ('{"expression":"1/0"}', None),
    ('{"expression":"2**(2**16)"}', None),
    ('{"expression":"9' + '9' * 70 + '**16"}', None),
    ('{"expression":"__import__(\"os\")"}', None),
    ('{"expression":"1","expression":"2"}', None),
    ('{"expression":"1","other":"2"}', None),
    ('{"expression":"1//2"}', None),
    ('{"expression":3}', None),
])
def test_calculator_is_exact_and_rejects_out_of_scope_arguments(raw, value):
    call = ToolCall(call_id="call_1", name="calculate", arguments=raw)
    output, entry = asyncio.run(execute(call, (CALCULATOR,)))
    assert entry.ok is (value is not None)
    assert json.loads(output.output).get("result") == value
    assert output.call_id == call.call_id


@pytest.mark.parametrize(("expression", "expected"), [
    ("log10(10)", "1"),
    ("ln(1)", "0"),
    ("sqrt(2)", "1.4142135623730950488016887242"),
    ("10**(1.0000000023e-9 - 9)", "1.00000000230258510095e-9"),
])
def test_scientific_results_have_approximation_metadata(expression, expected):
    call = ToolCall(call_id="check", name="calculate", arguments=json.dumps({"expression": expression}))
    output, entry = asyncio.run(execute(call, (CALCULATOR,)))
    value = json.loads(output.output)
    assert entry.ok and value["approximate"] is True
    assert abs(Decimal(value["result"]) - Decimal(expected)) < Decimal("1e-27")


@pytest.mark.parametrize(("end", "expected_rounds", "expected_runs", "status"), [
    ("stop", 2, 1, "complete"),
    ("length", 1, 0, "complete"),
    ("duplicate", 1, 0, "error"),
    ("unknown", 2, 1, "complete"),
    ("cancel", 2, 1, "cancelled"),
    ("unexpected_call", 3, 3, "complete"),
    ("empty_answer", 3, 1, "complete"),
    ("too_many_calls", 2, 2, "complete"),
    ("early_budget", 2, 1, "complete"),
])
def test_native_tool_replay_is_bounded_and_persists(tmp_path, end, expected_rounds, expected_runs, status):
    async def check():
        requests = []
        second = asyncio.Event()
        config = ProviderConfig()
        store = Store(tmp_path / "tools.sqlite3")
        store.initialize(config)
        conversation = store.create()
        harness = Harness(store)

        async def respond(request):
            match request.url.path:
                case "/health":
                    return httpx.Response(200, json={"service": "strata"})
                case "/v1/models":
                    return httpx.Response(200, json={"data": [{"id": "qwen4", "context_length": 8192}]})
                case "/metrics":
                    return httpx.Response(200, json={})
                case "/v1/messages/count_tokens":
                    raw = json.loads(request.content)
                    if "tools" in raw:
                        assert raw["tools"][0]["input_schema"]["additionalProperties"] is False
                    return httpx.Response(200, json={"input_tokens": 210})
            raw = json.loads(request.content)
            requests.append(raw)
            answer = {"type": "response.output_text.delta", "delta": "42"}
            if len(requests) == 1:
                call = {"type": "function_call", "status": "completed", "call_id": "call_1",
                        "name": "unknown" if end == "unknown" else "calculate", "arguments": '{"expression":"6*7"}'}
                replay = [{"type": "reasoning", "content": [{"type": "reasoning_text", "text": "Check."}]}, call]
                if end == "duplicate":
                    replay.append(call)
                elif end == "unexpected_call":
                    replay.extend(call | {"call_id": f"final_{index}", "arguments": f'{{"expression":"{index}+1"}}'}
                                  for index in range(1, 3))
                elif end == "too_many_calls":
                    replay.extend(call | {"call_id": f"call_{index}", "arguments": f'{{"expression":"{index}+1"}}'}
                                  for index in (2, 3))
                begin = [{"type": "response.reasoning_text.delta", "delta": "Check."},
                         {"type": "response.function_call_arguments.delta", "delta": '{"expr'}]
                usage = {"input_tokens": 205, "input_tokens_details": {"cached_tokens": 50}, "output_tokens": 40,
                         "output_tokens_details": {"reasoning_tokens": 30}}
            else:
                second.set()
                if end == "cancel":
                    await asyncio.sleep(30)
                replay = []
                begin = [answer]
                usage = {"input_tokens": 125, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 3}
                if len(requests) == 2 and end in ("unexpected_call", "empty_answer"):
                    begin = []
                    if end == "unexpected_call":
                        replay = [{"type": "function_call", "name": "calculate", "status": "completed",
                                   "call_id": "unexpected", "arguments": '{"expression":"2*3"}'}]
            if end == "length":
                event = {"type": "response.incomplete", "response": {
                    "usage": usage, "output": replay, "incomplete_details": {"reason": "max_output_tokens"},
                }}
            else:
                event = {"type": "response.completed", "response": {"usage": usage, "output": replay}}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text="".join(f"data: {json.dumps(packet)}\n\n" for packet in [*begin, event]))

        async def connected():
            return False

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            job = await harness.start(conversation.id, Generate(
                content="Use a calculator for six times seven.",
                settings=Settings(
                    verification="auto", max_tokens=1024,
                    agent=AgentLimits(calls=2 if end == "too_many_calls" else 3 if end == "unexpected_call" else 6,
                                      reasoning_tokens=120 if end == "early_budget" else None,
                                      rounds=2 if end == "cancel" else 5),
                ),
            ), PolyStrataProvider(client, config), config, connected)
            if end == "cancel":
                await asyncio.wait_for(second.wait(), 2)
                job.stop()
            await asyncio.wait_for(job.task, 2)
        message = store.conversation(conversation.id).messages[-1]
        assert len(requests) == expected_rounds
        assert len(message.tool_runs) == expected_runs
        assert len(message.inference_rounds) == expected_rounds
        assert message.status == status
        assert requests[0]["tool_choice"] == "auto"
        assert requests[0]["parallel_tool_calls"] is True
        if expected_rounds >= 2:
            second_request = requests[1]
            finish_only = end in ("cancel", "unexpected_call", "too_many_calls")
            assert requests[0]["max_output_tokens"] == 1024 - 341
            assert second_request["max_output_tokens"] == (984 if finish_only else 984 - 341)
            assert second_request["tool_choice"] == ("none" if finish_only else "auto")
            assert ("tools" in second_request) is not finish_only
            assert second_request["input"][:len(requests[0]["input"])] == requests[0]["input"]
            replay = second_request["input"][len(requests[0]["input"]):]
            assert replay[0]["content"][0]["text"] == "Check."
            assert replay[1]["call_id"] == replay[1 + expected_runs]["call_id"] == "call_1"
            assert json.loads(replay[1 + expected_runs]["output"]).get("result") == (None if end == "unknown" else "42")
        if end == "early_budget":
            assert requests[0]["reasoning_budget_tokens"] == 96
            assert requests[1]["reasoning_budget_tokens"] == 66
            assert message.metrics["first_tool_request_ms"].value <= message.metrics["first_tool_result_ms"].value
        if expected_rounds == 3:
            third_request = requests[2]
            assert third_request["max_output_tokens"] == 981
            assert third_request["reasoning"] == {"effort": "none"}
            assert "tools" not in third_request
            assert all("type" not in item for item in third_request["input"])
            assert '6*7' in third_request["input"][-1]["content"]
            assert message.metrics["output_tokens"].value == 46
            assert message.metrics["metered_rounds"].value == 3
            assert message.content == "42"
        if end == "too_many_calls":
            assert message.inference_rounds[0].finish_reason == "tool_calls"
            assert message.content == "42"
        if end == "stop":
            assert message.content == "42"
            assert message.metrics["input_tokens"].value == 330
            assert message.metrics["output_tokens"].value == 43
            assert message.metrics["cached_tokens"].value == 50
        elif end == "cancel":
            assert "output_tokens" not in message.metrics
            assert message.inference_rounds[0].metrics["output_tokens"].value == 40
        elif end == "length":
            assert message.finish_reason == "length"
        elif end == "duplicate":
            assert "repeated a tool call ID" in message.error

    asyncio.run(check())
