import json
import re
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.tool_routing import match_request


@pytest.mark.parametrize(("prompt", "expected", "tool"), [
    ("Use the calculator to evaluate 982451653 × 961748941. Return only the integer.",
     "944871836856449473", "calculate"),
    ("/calc (0.48 + 0.17) / 0.91", "5/7", "calculate"),
    ("What is 24 times 18?", "432", "calculate"),
    ("Convert -40 °F to °C", "-40 °C", "convert_units"),
    ("Convert 70 inches to cm", "177.8 cm", "convert_units"),
    ("Convert 1000 mL to L", "1 L", "convert_units"),
    ("Convert 7 kg to seconds", "Use a valid number and compatible supported units.", "convert_units"),
    ('Validate this JSON: {"name":"Barnum","items":[true,null]}', "Valid JSON.", "validate_json"),
    ('/json {"name":NaN}', "Invalid JSON. Use standard JSON values and finite numeric literals.", "validate_json"),
    ('/json {"name":}', "Invalid JSON at line 1, column 9. Expecting value.", "validate_json"),
    ("What time is it in UTC?", None, "read_clock"),
])
def test_complete_local_requests_skip_provider_and_persist(tmp_path, prompt, expected, tool):
    def unavailable(_):
        pytest.fail("Direct local tools should not contact the provider")

    with TestClient(create_app(tmp_path / "tools.db", transport=httpx.MockTransport(unavailable)),
                    base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()
        route = f"/api/conversations/{chat['id']}"
        response = client.post(route + "/generate", json={"content": prompt, "settings": {"verification": "auto"}})
        assert response.status_code == 200
        assert '"type":"generation_finished"' in response.text
        reply = client.get(route).json()["messages"][-1]
        assert reply["status"] == "complete"
        assert reply["tool_runs"][0]["name"] == tool
        assert reply["context"]["policy"]["tool_mode"] == "direct"
        assert reply["metrics"]["inference_rounds"]["value"] == 0
        assert "output_tokens" not in reply["metrics"]
        if expected is None:
            assert re.fullmatch(r"It’s \*\*\d{1,2}:\d\d [AP]M UTC\*\* on \w+day, \w+ \d{1,2}, \d{4}\.", reply["content"])
        else:
            assert reply["content"] == expected


@pytest.mark.parametrize("prompt", [
    "What is 42?", "Use the calculator tool", "Calculate where x^2 = 4.",
    "Convert the previous measurements to feet", "Tell me a story about the current time",
    "Calculate 5*7 and then write a poem", "What time is it in Tokyo?",
])
def test_ambiguous_or_multipart_requests_are_not_guessed(prompt):
    assert match_request(prompt) is None


def test_explanation_gets_result_before_first_inference(tmp_path):
    requests = []

    def respond(request):
        match request.url.path:
            case "/health":
                return httpx.Response(200, json={"service": "strata"})
            case "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "qwen4", "context_length": 8192}]})
            case "/v1/messages/count_tokens":
                assert "tools" not in json.loads(request.content)
                return httpx.Response(200, json={"input_tokens": 110})
            case "/metrics":
                return httpx.Response(200, json={})
        requests.append(json.loads(request.content))
        packets = [
            {"type": "response.output_text.delta", "delta": "The result is 42."},
            {"type": "response.completed", "response": {"usage": {"input_tokens": 133, "output_tokens": 7}}},
        ]
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text="".join(f"data: {json.dumps(packet)}\n\n" for packet in packets))

    with TestClient(create_app(tmp_path / "tools.db", transport=httpx.MockTransport(respond)),
                    base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()
        route = f"/api/conversations/{chat['id']}"
        response = client.post(route + "/generate", json={
            "content": "Use the calculator to evaluate 6*7. Explain in one line.",
            "settings": {"verification": "auto"},
        })
        assert '"type":"generation_finished"' in response.text
        assert len(requests) == 1 and "tools" not in requests[0]
        assert '"result": "42"' in requests[0]["input"][-1]["content"]
        reply = client.get(route).json()["messages"][-1]
        assert reply["context"]["policy"]["tool_mode"] == "before_inference"
        metrics = reply["metrics"]
        assert metrics["first_tool_result_ms"]["value"] <= metrics["first_generated_ms"]["value"]
        assert metrics["inference_rounds"]["value"] == 1
