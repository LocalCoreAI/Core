"""Earlier tool calls stay in the model's view, in order, within the space that is free."""
import asyncio
import json

from backend.contracts import Capabilities, Message, Model, Settings, ToolRun
from backend.harness import prepare
from backend.providers import PolyStrataProvider
from backend.recall import FULL, SHORT, choose, replay, web_memory
from backend.store import now
from backend.tool_registry import ToolCall, ToolOutput
from backend.web_tools import cite, uncite

URL = "https://example.org/a"


class Provider:
    async def count_prompt(self, messages, settings):
        return sum(len(json.dumps(PolyStrataProvider._counted(m))) // 4 for m in messages)

    async def count_with_tools(self, messages, settings, tools):
        return await self.count_prompt(messages, settings)

    def generation_parameters(self, settings):
        return {}


def search(number, url, text="An excerpt."):
    return ToolRun(name="web_search", ok=True, status="succeeded", duration_ms=1, inputs={"query": f"query {number}"}, output=json.dumps(
        {"retrieved": "now", "sources": [{"id": 1, "url": url, "title": f"Title {number}", "text": text}]}))


def page(url, text):
    return ToolRun(name="read_page", ok=True, status="succeeded", duration_ms=1, inputs={"pages": [url], "find": "x"}, output=json.dumps(
        {"retrieved": "now", "sources": [{"id": 1, "url": url, "title": "Page", "text": text}]}))


def chat(*turns, ask="Did you really search?"):
    history = []
    for index, (question, answer, runs) in enumerate(turns):
        history += [Message(id=f"u{index}", role="user", content=question, created_at=now()),
                    Message(id=f"a{index}", role="assistant", content=answer, created_at=now(), tool_runs=runs)]
    return [*history, Message(id="last", role="user", content=ask, created_at=now())]


def plan(history, native=True, window=32768, **settings):
    model = Model(id="m", context=window, capabilities=Capabilities(tool_transport="responses" if native else None))
    return asyncio.run(prepare(Provider(), model, history, Settings(max_tokens=1024, **settings)))


def test_calls_and_results_come_before_the_reply_that_used_them():
    history = chat(("What day is it?", f"Monday ([example.org]({URL})).", [search(1, URL), page(URL, "Monday it is.")]))
    items = plan(history).messages
    kinds = [type(item).__name__ if isinstance(item, (ToolCall, ToolOutput)) else item.role for item in items]
    assert kinds == ["system", "user", "ToolCall", "ToolOutput", "ToolCall", "ToolOutput", "assistant", "user"]
    assert json.loads(items[2].arguments) == {"query": "query 1"} and items[2].call_id == items[3].call_id
    assert "An excerpt." in items[3].output and "Monday it is." in items[5].output
    # The model sees the number it wrote, not the link that Core made from it.
    assert items[6].content == "Monday [1]."
    assert "really happened" in items[0].content


def test_other_providers_get_the_same_record_as_text():
    items = plan(chat(("Q", "A", [search(1, URL)])), native=False).messages
    assert [item.role for item in items] == ["system", "user", "assistant", "user"]
    assert "web_search" in items[-1].content and URL in items[-1].content and items[-1].content.endswith("Did you really search?")


def test_source_numbers_do_not_repeat_across_turns():
    history = chat(("a", "x", [search(1, URL)]), ("b", "y", [search(2, "https://example.org/b"), search(3, URL)]))
    prepared = plan(history)
    assert prepared.web.links == [URL, "https://example.org/b"]
    outputs = [item.output for item in prepared.messages if isinstance(item, ToolOutput)]
    assert "[1] Title 1" in outputs[0] and "[2] Title 2" in outputs[1] and "[1] Title 3" in outputs[2]


def test_old_results_shorten_before_new_ones_and_never_take_the_answers_room():
    turns = [(f"q{i}", f"a{i}", [page(f"https://example.org/{i}", f"start{i} " + "word " * 1500)]) for i in range(8)]
    history = chat(*turns)
    memory = web_memory(history)
    kept = choose(history, memory, 9000)
    assert kept["a7"] == replay(history[15], memory, FULL) and kept["a0"] == replay(history[1], memory, SHORT)
    prepared = plan(history, window=8192)
    assert prepared.settings.max_tokens == 1024
    outputs = [item.output for item in prepared.messages if isinstance(item, ToolOutput)]
    assert outputs and "start7" in outputs[-1]
    # A nearly full context gives up the records, not the answer.
    crowded = plan([*history[:-1], Message(id="big", role="user", content="x " * 9000, created_at=now())], window=8192)
    assert crowded.settings.max_tokens == 1024


def test_the_short_form_keeps_the_sources_the_reply_used():
    run = search(1, URL)
    data = json.loads(run.output)
    data["sources"] += [{"id": i, "url": f"https://example.org/{i}", "title": f"Other {i}", "text": "x"} for i in range(2, 9)]
    run.output = json.dumps(data)
    history = chat(("q", "Yes ([example.org](https://example.org/7)).", [run]))
    output = replay(history[1], web_memory(history), SHORT)[1].output
    assert "[7] Other 7" in output and "Other 6" not in output and "8 results. 7 are left out of this copy" in output and "complete result when you wrote" in output


def test_failed_and_code_calls_are_kept_and_long_values_stay_valid():
    runs = [ToolRun(name="python", ok=False, status="failed", output="", error_code="denied", duration_ms=1, inputs={"code": "print(1)\n" * 900}),
            ToolRun(name="python", ok=True, status="running", output="", duration_ms=1)]
    call, output = replay(chat(("q", "a", runs))[1], web_memory([]), FULL)
    assert "[shortened afterwards]" in json.loads(call.arguments)["code"] and output.output == "denied"


def test_links_and_numbers_convert_both_ways():
    memory = web_memory(chat(("q", "a", [search(1, URL), search(2, "https://example.com/b_(c)")])))
    text = "One. Two. [1, 2]"
    assert cite("One [1]. Two [1, 2].", memory) == cite(text, memory)
    assert uncite(cite(text, memory), memory) == text
    foreign = "See ([x.org](https://x.org/y))."
    assert uncite(foreign, memory) == foreign
    assert cite("Use items[1] here [1].", memory, searched=False) == f"Use items[1] here. ([example.org]({URL}))"
