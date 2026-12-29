"""Core's built-in prompt reaches chats, yields to the user and stays out of benchmarks."""
import asyncio
from datetime import date
from pathlib import Path

from backend.contracts import Capabilities, Message, Model, Settings
from backend.harness import prepare
from backend.identity import day_text
from backend.persona import core_prompt
from backend.store import now


class Provider:
    async def count_prompt(self, messages, settings, tools=()):
        return sum(len(m.content) // 4 for m in messages)

    def generation_parameters(self, settings):
        return {}


def system(**settings):
    model = Model(id="local-model", context=16384, capabilities=Capabilities())
    history = [Message(id="1", role="user", content="Who are you?", created_at=now())]
    plan = asyncio.run(prepare(Provider(), model, history, Settings(**settings)))
    return next((m.content for m in plan.messages if m.role == "system"), "")


def test_identity_date_and_model():
    text = core_prompt("local-model")
    assert text.startswith("You are Core") and "local-model" in text
    whole = system()
    assert whole.startswith("You are Core") and day_text(date.today()) in whole[-1200:]
    assert len(text) < 2800 and len(whole) < 4600


def test_user_instructions_follow_and_win():
    text = system(system_prompt="Talk like a pirate.")
    assert text.index("You are Core") < text.index("follow them.") < text.index("Talk like a pirate.")
    assert "own instructions" not in system()


def test_can_be_turned_off():
    assert "You are Core" not in system(core_prompt=False)
    assert "You are Core" not in system(context_window=2048)
    assert "Use SI." in system(core_prompt=False, system_prompt="Use SI.")


def test_old_profiles_get_it_and_benchmarks_do_not():
    assert Settings.model_validate_json('{"model":"x"}').core_prompt
    source = (Path(__file__).parents[1] / "backend/lab.py").read_text(encoding="utf-8")
    assert source.count("Settings(model") == 0 and source.count("Settings(core_prompt=False") >= 2


def test_core_mentions_web_only_when_it_could_help():
    from backend.persona import WEB_OFF
    for text, expected in (("What is the latest iPhone?", True), ("Write a poem about rain", False)):
        for mode in ("off", "auto", "local"):
            history = [Message(id="u", role="user", content=text, created_at=now())]
            plan = asyncio.run(prepare(Provider(), Model(id="m", context=32768, capabilities=Capabilities()), history, Settings(verification=mode)))
            joined = "".join(item.content for item in plan.messages)
            assert (WEB_OFF in joined) is expected, (text, mode)


def test_charts_are_asked_for_and_not_mistaken_for_a_stuck_reply():
    from backend.reasoning import stuck
    text = core_prompt("m")
    assert "bar chart" in text and "```text" in text
    chart = "Totals.\n\n```text\n" + "".join(f"Month {n:2}   {'█' * 20} 100\n" for n in range(1, 13)) + "```"
    assert all(stuck(chart[:end]) is None for end in range(1, len(chart) + 1))
