"""Answer checks, circular thinking, recovery from cut-off or dropped replies, and the worksheet calculator."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_agent import completed, naming

from backend import checks, reasoning
from backend.app import create_app
from backend.builtin_tools import CALCULATOR
from backend.checks import corrected, review
from backend.contracts import Settings
from backend.tool_registry import ToolContext, ToolFailure

TABLE = "| Metric | A | B | C |\n|---|---|---|---|\n| Expected time per success | 147.44 s | 137.08 s | 115.50 s |\n\n"


@pytest.mark.parametrize("answer,kind", [
    ("First 3 × 4 = 13, so 13 boxes.", "arithmetic"), ("That is 1,200 × 3 = 3,700 units.", "arithmetic"),
    (TABLE + "B is the slowest per success.", "conclusions"),
    ("B needs 93.8% accuracy, so it is unreachable.", "conclusions"),
    ("It takes 115 s, 40% faster than 147 s.", "conclusions"),
])
def test_planted_slips_are_found(answer, kind):
    assert kind in {item.kind for item in review(answer, "Compare configurations A, B and C.").findings}


@pytest.mark.parametrize("answer", [
    "12,000 / 1,750 = 6.86 s, and 1/3 = 33%.", TABLE + "C is the fastest per success. A is the slowest.",
    "Accuracy of 105% would be needed, which is unreachable.", "Set x = 4 and y = x + 3.", "```python\nx = 3 * 4 == 13\n```", "Hello! How can I help?",
    "Exactly 2 red: C(5,2)×7 = 70, and C(5,3) = 10.", "It takes 3,5 × 2 = 7 hours.", "f(2) + 3 = 9.",
])
def test_correct_answers_pass(answer):
    assert not review(answer, "Compare configurations A, B and C.").findings


def test_corrections_apply_only_when_exact():
    edit = "<<<<<<< SEARCH\n3 × 4 = 13\n=======\n3 × 4 = 12\n>>>>>>> REPLACE"
    assert corrected("So 3 × 4 = 13.", edit) == "So 3 × 4 = 12."
    assert corrected("So 3 × 4 = 13 and 3 × 4 = 13.", edit) is None
    assert corrected("Nothing to change.", "I agree with the answer.") is None


def test_loop_guard_stops_circles_and_leaves_real_work_alone():
    guard = reasoning.LoopGuard()
    assert any(guard.feed("Wait, let me check the total again. It is 42, and the first value is 17, so the answer holds. ") for _ in range(200))
    guard = reasoning.LoopGuard()
    assert not any(guard.feed(f"Step {i}: row {i} has {i * 7} items, which leaves {i * 13 % 97} for shelf {i % 11}. ") for i in range(400))


def calculate(text):
    return CALCULATOR.handler(CALCULATOR.arguments(expression=text), ToolContext(Settings()))


def test_worksheet_names_percentages_and_errors():
    out = json.dumps(calculate("prefill = 12,000 / 1750\ndecode = 5900 / 48\ntotal = prefill + decode\nmax(total, 100) / 86%").model_dump())
    assert "129.77" in out and "150.89977" in out
    for text, value in (("5 / 50%", "10"), ("200*10%", "20"), ("6/(20+30)%", "12"), ("17 % 5", "2"), ("50%", "0.5"), ("2*(1+5%)", "2.1"), ("comb(12,3)", "220"), ("comb(5,2)*7 + comb(5,3)", "80"), ("perm(5,2)", "20")):
        assert calculate(text).model_dump()["result"] == value, text
    shown = json.dumps(calculate("a = 12,000 / 4\nb = a + 1\na, b, max(a, b)").model_dump())
    assert "3000" in shown and "3001" in shown
    with pytest.raises(ToolFailure):
        calculate("a = 1\nb = a / 0")


def client(tmp_path, respond):
    """A model that thinks and answers. `respond` gets each generation request."""
    seen = []

    def handler(request):
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"service": "strata"})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen4", "context_length": 32768}]})
        if path == "/metrics":
            return httpx.Response(200, json={})
        if path == "/v1/messages/count_tokens":
            return httpx.Response(200, json={"input_tokens": 450})
        body = json.loads(request.content) if request.content else {}
        if not body.get("stream"):
            return httpx.Response(200, json={"output": []})
        if naming(body):
            return completed(answer="A chat")
        seen.append(body)
        return respond(len(seen), body)
    return seen, TestClient(create_app(tmp_path / "r.db", transport=httpx.MockTransport(handler)), base_url="http://localhost")


def ask(api, text, **settings):
    chat = api.post("/api/conversations").json()["id"]
    reply = api.post(f"/api/conversations/{chat}/generate", json={"content": text, "settings": {"verification": "auto", **settings}})
    assert reply.status_code == 200, reply.text
    return api.get(f"/api/conversations/{chat}").json()["messages"][-1]


def test_a_slip_is_corrected_and_reported(tmp_path):
    edit = "<<<<<<< SEARCH\n17 × 23 = 401\n=======\n17 × 23 = 391\n>>>>>>> REPLACE"
    seen, api = client(tmp_path, lambda n, body: completed(answer="So 17 × 23 = 401." if n == 1 else edit))
    with api:
        message = ask(api, "Work out 17 crates of 23 bottles and explain it step by step.")
    assert message["content"] == "So 17 × 23 = 391." and len(seen) == 2
    assert message["checks"][0]["status"] == "corrected"


def test_an_unfixed_slip_stays_open(tmp_path):
    seen, api = client(tmp_path, lambda n, body: completed(answer="So 17 × 23 = 401." if n == 1 else "Looks right to me."))
    with api:
        message = ask(api, "Work out 17 crates of 23 bottles and explain it step by step.")
    assert message["content"] == "So 17 × 23 = 401." and message["checks"][0]["status"] == "open"


def test_a_dropped_connection_is_retried_once(tmp_path):
    def respond(n, body):
        if n == 1:
            raise httpx.ReadError("dropped")
        return completed(answer="Hello again.")
    seen, api = client(tmp_path, respond)
    with api:
        assert ask(api, "Hello there")["content"] == "Hello again." and len(seen) == 2


def test_a_cut_off_answer_is_continued(tmp_path):
    def respond(n, body):
        reply = completed(answer="The first half, " if n == 1 else "and the second half.")
        if n > 1:
            return reply
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=reply.text.replace("response.completed", "response.incomplete").replace(
            '"output": []', '"output": [], "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}'))
    seen, api = client(tmp_path, respond)
    with api:
        message = ask(api, "Tell me a long story about two halves.", output="auto")
    assert message["content"] == "The first half, and the second half." and message["finish_reason"] != "length" and len(seen) == 2


def test_the_model_is_told_when_its_tools_are_used_up(tmp_path):
    from test_agent import call as request_call

    def respond(n, body):
        if n == 1:
            return completed(*(request_call("calculate", json.dumps({"expression": f"{i} * 7919"}), f"c{i}") for i in range(2, 8)))
        return completed(answer="All totals are in.")
    seen, api = client(tmp_path, respond)
    with api:
        message = ask(api, "Calculate the product of 7919 with each of the numbers from 1 to 9, one at a time, then compare them.")
    assert message["content"] == "All totals are in."
    final = json.dumps(seen[-1]["input"])
    assert "No more tool calls are available" in final and "No more tool calls" not in json.dumps(seen[0]["input"])


def test_an_answer_stuck_on_one_symbol_is_replaced(tmp_path):
    seen, api = client(tmp_path, lambda n, body: completed(answer="Two more reads." + " /" * 200 if n == 1 else "The real answer."))
    with api:
        message = ask(api, "Explain in detail why bridges have expansion joints, step by step.")
    assert message["content"] == "The real answer." and message["status"] == "complete" and len(seen) == 2


def test_filler_is_told_apart_from_layout():
    assert reasoning.filler("Reading. " + "/ " * 90) and reasoning.filler("!" * 90)
    for text in ("-" * 200, "| " + "--- | " * 40, "ha " * 12, "=" * 120, "0, 1, 2, 3, " * 30, "word " * 5):
        assert not reasoning.filler(text), text


def test_a_failed_hardware_reading_keeps_the_answer(tmp_path, monkeypatch):
    from backend.providers import PolyStrataProvider

    async def broken(self):
        raise ValueError("bad reading")
    monkeypatch.setattr(PolyStrataProvider, "hardware_sample", broken)
    _, api = client(tmp_path, lambda n, body: completed(answer="Fine."))
    with api:
        message = ask(api, "Hello there")
    assert message["status"] == "complete" and message["content"] == "Fine."


POWERED = "| Metric | A | B | C |\n|---|---|---|---|\n| Accuracy | 88% | 79% | 86% |\n| Power consumption | 145 W | 180 W | 165 W |"
TIMED = "| Metric | A | B | C |\n|---|---|---|---|\n| Time per attempt | 129.7 s | 108.3 s | 99.3 s |\n| Expected time per success | 147.4 s | 137.1 s | 115.5 s |\n"


def test_joules_are_not_watt_hours():
    wrong = TIMED + "| Energy per success | 21,379 Wh | 24,674 Wh | 19,058 Wh |"
    finding = review(wrong, POWERED).findings[0]
    assert finding.kind == "arithmetic" and "3,600" in finding.detail
    assert not review(TIMED + "| Energy per success | 5.94 Wh | 6.85 Wh | 5.29 Wh |", POWERED).findings
    assert not review(TIMED + "| Energy per success | 21,379 J | 24,674 J | 19,058 J |", POWERED).findings


def test_a_loosely_worded_ranking_must_fit_some_column():
    assert review(TIMED + "\nB's speed is a trap: its 79% accuracy makes it the slowest to a usable result.", POWERED).findings
    assert not review(TIMED + "\nC is the fastest to a usable result.\n\nB is the slowest to install.", POWERED).findings


def test_the_users_own_hardware_is_not_doubted():
    asked = "I have an Intel Core Ultra 7 270K Plus and I want to upgrade."
    assert review('Your "Core Ultra 7 270K Plus" is taken as given; I couldn\'t match it to a known product, version 1.', asked).findings
    assert not review("I could not find 1 benchmark that ran on the 270K Plus.", asked).findings


def test_sources_can_be_added_while_a_chat_is_named(tmp_path):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    app = create_app(tmp_path / "core.db")
    with TestClient(app, base_url="http://127.0.0.1") as api:
        harness, chat = app.state.harness, api.post("/api/conversations", json={}).json()["id"]
        add = lambda: api.post(f"/api/conversations/{chat}/documents", json={"name": "a.txt", "body": "text"}).status_code  # noqa: E731
        harness.maintenance = harness.naming = True
        assert add() == 200
        harness.naming = False
        assert add() == 409
        harness.maintenance = False


@pytest.mark.parametrize("answer", [
    "Minimum accuracy for C to beat B: 93.8%.", "C is fastest per attempt and cheapest per successful result.", "C wins despite a 2-point gap vs. A: fastest per success (115.5 s) and lowest energy.",
    "Unverified: any gain on your 270K Plus, no benchmark exists in the notes for version 1.",
])
def test_careful_wording_is_left_alone(answer):
    assert not review(TIMED + "| Energy per success | 5.94 Wh | 6.85 Wh | 5.29 Wh |\n| Successful tasks | 195 | 210 | 249 |\n\n" + answer, "I have a 270K Plus.\n" + POWERED).findings


@pytest.mark.parametrize("claim", ["B is strictly dominated (lowest accuracy, slowest to success, highest energy).", "B is dominated: slowest per success, least accurate, highest power draw."])
def test_rankings_in_brackets_and_beside_formulas_are_checked(claim):
    grid = TIMED + "| Energy per success (time × W ÷ 3600) | 5.94 Wh | 6.85 Wh | 5.29 Wh |\n\n"
    assert [f for f in review(grid + claim, POWERED).findings if "147.4" in f.detail]
    assert not review(grid + "C has the highest accuracy except A's 88%, and lowest energy per success.", POWERED).findings


def test_circling_before_any_tool_ran_leads_to_tools(tmp_path):
    from test_agent import call, completed
    circles = "Wait, let me check the plan again. I should add 40 and 2 first, then I should answer the question. " * 200

    def respond(n, body):
        if n == 1:
            packets = [{"type": "response.reasoning_text.delta", "delta": circles[i:i + 200]} for i in range(0, len(circles), 200)]
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(f"data: {json.dumps(p)}\n\n" for p in packets).encode())
        if n == 2:
            assert body["tool_choice"] == "auto"
            assert "No tool has run yet" in json.dumps(body["input"])
            return completed(call("calculate", json.dumps({"expression": "40+2"}), "c"))
        assert body.get("reasoning", {}).get("effort") != "none"
        return completed(answer="It is 42.")
    seen, api = client(tmp_path, respond)
    with api:
        message = ask(api, "Compare the two plans in detail and work out the expected total.")
    assert message["content"] == "It is 42." and message["finish_reason"] == "stop" and message["tool_runs"][0]["ok"] and len(seen) == 3


PLACEHOLDER = "[System: Empty message content sanitised to satisfy protocol]\n\n"


def test_repeated_passages_are_told_apart_from_real_text():
    lead = "One more thing to pin down: the file size.\n\n"
    assert lead.rstrip() == (lead + PLACEHOLDER * 7)[:reasoning.stuck(lead + PLACEHOLDER * 7)].rstrip()
    # Arriving in small pieces, a cut in the middle of a copy counts as well.
    assert 0 <= reasoning.stuck(lead + (PLACEHOLDER * 9)[:-20]) <= len(lead)
    assert reasoning.stuck("Fine. " + "I will look up the file size first. " * 8) is not None
    assert reasoning.stuck("Reading." + " /" * 90) is not None
    grid = "```python\n" + "    [zero, zero, zero, zero],\n" * 12
    for text in (grid, "| same cell | same cell | same cell |\n" * 12, "I will not talk in class.\n" * 4, "- Buy milk today\n- Buy bread today\n" * 3, "=" * 400):
        assert reasoning.stuck(text) is None, text
    assert reasoning.stuck("I will not talk in class.\n" * 20, 'Write "I will not talk in class." 20 times') is None


def test_an_answer_that_repeats_a_line_is_replaced(tmp_path):
    seen, api = client(tmp_path, lambda n, body: completed(answer="One more look.\n\n" + PLACEHOLDER * 40 if n == 1 else "The real answer."))
    with api:
        message = ask(api, "Explain in detail why bridges have expansion joints, step by step.")
    assert message["content"] == "The real answer." and message["status"] == "complete" and len(seen) == 2
    assert "broke down into repeated text" in json.dumps(seen[1]["input"])


def test_a_long_answer_before_the_repetition_is_kept(tmp_path):
    good = " ".join(f"Point {i} explains joint number {i} with its own reason." for i in range(20))
    seen, api = client(tmp_path, lambda n, body: completed(answer=good + "\n\n" + PLACEHOLDER * 40 if n == 1 else " And that is all."))
    with api:
        message = ask(api, "Explain in detail why bridges have expansion joints, step by step.")
    assert message["content"].startswith(good) and message["content"].endswith("And that is all.") and "sanitised" not in message["content"]


@pytest.mark.parametrize("line", ["√(112.9/7) = 4.016", "SE = √(0.36 × 0.64 / 200) = 0.0339", "√ (16) = 4", "∛(8 + 19) = 3"])
def test_roots_are_not_read_as_plain_fractions(line):
    """A real chat showed three warnings that were all wrong, because the root sign was skipped."""
    assert not checks.review(line, "", [], "").findings


def test_a_plan_may_draft_the_same_code_twice_but_not_go_in_circles():
    draft = " ".join(f"value{n} = step({n})" for n in range(200)) + " "
    other = " ".join(f"thought{n} about rule {n * 7}" for n in range(900)) + " "
    circle = " ".join(f"case{n} is still open" for n in range(120)) + " "
    assert reasoning.LoopGuard().feed(draft + other + draft)
    guard = reasoning.LoopGuard(drafting=True)
    assert not any(guard.feed(text) for text in (draft, other, draft))
    guard = reasoning.LoopGuard(drafting=True)
    assert any(guard.feed(circle) for _ in range(14))
