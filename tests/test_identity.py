"""Name, date and personality: what the model is told, what the clock answers and what is put right afterwards."""
import asyncio
import json
from datetime import date, datetime, timezone

import pytest

from backend.builtin_tools import match_clock
from backend.contracts import Capabilities, Message, Model, Settings
from backend.harness import prepare
from backend.identity import PERSONALITIES, always_true, enforced, stamp, stamped, wrong_dates
from backend.store import now

TODAY = date(2026, 12, 29)     # A Tuesday.
RIGHT = "Tuesday, December 29, 2026"


class Provider:
    async def count_prompt(self, messages, settings, tools=()):
        return sum(len(m.content) // 4 for m in messages)

    def generation_parameters(self, settings):
        return {}


def request(*texts, **settings):
    history = [Message(id=str(n), role="user" if n % 2 == 0 else "assistant", content=text, status="complete", created_at=now()) for n, text in enumerate(texts)]
    return asyncio.run(prepare(Provider(), Model(id="m", context=16384, capabilities=Capabilities()), history, Settings(**settings))).messages


@pytest.mark.parametrize(("text", "part"), [
    ("What the date", "date"), ("what day is it", "date"), ("What day is it?", "date"), ("whats the date", "date"), ("What’s today’s date?", "date"),
    ("hey core what's the date today", "date"), ("can you tell me the date please", "date"), ("what is today?", "date"), ("whats today", "date"), ("date today", "date"),
    ("what day of the week is it", "date"), ("what year is it", "date"), ("what month is it right now", "date"), ("do you know what day it is", "date"),
    ("what is the current date", "date"), ("/date", "date"), ("what time is it", "time"), ("whats the time rn", "time"), ("/time", "time"),
    ("what is the date and time", "datetime"), ("what is the local time", "time"), ("What time is it in UTC?", "time"), ("current UTC time", "time"),
])
def test_plain_questions_go_to_the_clock(text, part):
    found = match_clock(text)
    assert found and found[0]["part"] == part and found[0]["zone"] == ("utc" if "UTC" in text else "local")


@pytest.mark.parametrize("text", [
    "What time is it in Tokyo?", "what day is christmas", "what date is easter this year", "what is a good time to visit", "what day is it tomorrow", "today", "what a day",
    "what's the date of the moon landing", "what is time", "what day was it yesterday", "write the date in French", "what is the time complexity", "is it time", "who are you", "what's new today",
    "what's the date in 90 days", "what time is it and who won the game", "is today a holiday", "it is what it is", "what is it", "what is the year 2000 bug",
])
def test_other_questions_do_not(text):
    assert match_clock(text) is None


@pytest.mark.parametrize(("answer", "fixed"), [
    ("Today is Thursday, July 9, 2026.", f"Today is {RIGHT}."),
    ("Today is **Thursday, July 9, 2026**.", f"Today is **{RIGHT}**."),
    ("Today is **Thursday**, July 9, 2026.", f"Today is **{RIGHT}**."),
    ("It's Saturday, December 27, 2025.", f"It's {RIGHT}."),
    ("It’s **Saturday**.", "It’s **Tuesday**."),
    ("Saturday, December 27, 2025", RIGHT),
    ("**Saturday, December 27, 2025**", f"**{RIGHT}**"),
    ("The current date is July 9th, 2026, so summer.", "The current date is December 29, 2026, so summer."),
    ("Today's date is 9 July 2026.", "Today's date is December 29, 2026."),
    ("Today is 2026-07-09.", "Today is 2026-12-29."),
    ("Today is Monday, December 29, 2026.", f"Today is {RIGHT}."),
    ("Today is July 9.", "Today is December 29."),
    ("**Today:** Thursday, July 9, 2026", f"**Today:** {RIGHT}"),
])
def test_a_wrong_date_is_put_right(answer, fixed):
    text, changes = enforced(answer, "so what is the date today", Settings(), TODAY)
    assert text == fixed and changes
    assert enforced(fixed, "so what is the date today", Settings(), TODAY) == (fixed, [])


@pytest.mark.parametrize(("answer", "asked"), [
    (f"Today is {RIGHT}.", "date?"), ("Today is a good day for a walk on Friday, July 9, 2027.", "plans?"),
    ("If today is Friday, the deadline is Monday.", "when is it due"), ("Christmas is on Friday, December 25, 2026.", "when is christmas"),
    ("The letter said today is July 4, 1776.", "summarize the letter"), ("```\nToday is July 9, 2026\n```", "show the output"),
    ("Today is Monday, May 4, 1987, and the rain has not stopped.", "write a short story"), ("Today is Friday, July 9, 2027.", "Translate: Hoy es viernes 9 de julio de 2027"),
    ("Today is Wednesday, December 30, 2026 in Tokyo.", "date in Tokyo"), ("It's July 9, 2026 when the update ships.", "when does it ship"),
    ("> Today is July 9, 2026\n\nThat line is from the log.", "explain the log"), ("Tomorrow is Wednesday, December 30, 2026.", "tomorrow?"),
])
def test_other_dates_are_left_alone(answer, asked):
    assert enforced(answer, asked, Settings(), TODAY) == (answer, [])


FUTURE = "Friday, February 12, 2027"
SENTENCE = "Now answer the same question in a complete sentence beginning \u201c45 days from today is\u201d."


@pytest.mark.parametrize("answer", [
    f"45 days from today is {FUTURE}.", f"**45 days from today is {FUTURE}.**", f"45 days from today is **{FUTURE}**.",
    f"The sum is 171,700.\n\n**45 days from today is {FUTURE}.** Enjoy.", "45 days from\ntoday is February 12, 2027.",
    "A week from today is Tuesday, January 5, 2027.", "The day after today is Wednesday, December 30, 2026.", "The day before today is Monday.",
    "Two weeks ago today is December 15, 2026.", "Six weeks before today's date is November 17, 2026.", "45 days after the current date is 2027-02-12.",
    "Forty-five days on from today is February 12.", "Counting forward, 45 days past today is Friday.", "- 45 days from today is February 12, 2027",
    "| 45 days from today is | x |\n45 days from today is 2027-02-12", "The deadline counted from today is Friday, February 12, 2027.",
    "So 45 days from today is Friday.", "Exactly one year from today is Wednesday, December 29, 2027.", f"Today is {RIGHT}, and 45 days from today is {FUTURE}.",
    "Today is February 12, 2027 minus 45 days.",
])
@pytest.mark.parametrize("asked", [SENTENCE, "What date and weekday is 45 days from today?", "what is the date today", "Use Python to add numbers. Then tell me what day it is in 45 days."])
def test_a_date_counted_from_today_is_not_today(answer, asked):
    assert enforced(answer, asked, Settings(), TODAY) == (answer, [])


@pytest.mark.parametrize(("answer", "fixed"), [
    (f"Today is Thursday, July 9, 2026. 45 days from today is {FUTURE}.", f"Today is {RIGHT}. 45 days from today is {FUTURE}."),
    (f"45 days from today is {FUTURE}, since today is Thursday, July 9, 2026.", f"45 days from today is {FUTURE}, since today is {RIGHT}."),
    ("Because today is July 9, 2026, the deadline has passed.", "Because today is December 29, 2026, the deadline has passed."),
    ("I can confirm that today is July 9, 2026.", "I can confirm that today is December 29, 2026."),
    ("- Today is July 9, 2026", "- Today is December 29, 2026"), ("**Note:** today's date is 2026-07-09.", "**Note:** today's date is 2026-12-29."),
])
def test_a_wrong_today_next_to_another_date_is_still_put_right(answer, fixed):
    text, changes = enforced(answer, SENTENCE, Settings(), TODAY)
    assert text == fixed and len(changes) == 1


def test_date_check_follows_its_switch_and_the_time_line_is_not_repeated():
    wrong = "Today is Thursday, July 9, 2026."
    assert enforced(wrong, "date", Settings(date_awareness=False), TODAY) == (wrong, [])
    assert enforced(f"[{RIGHT}, 3:25 PM]\nHello.", "hi", Settings(), TODAY)[0] == "Hello."
    assert wrong_dates(wrong, "pretend it is summer", TODAY) == []


@pytest.mark.parametrize(("answer", "expected"), [
    ("I'm Qwen, a large language model developed by Alibaba Cloud. I can help.", "I'm Core, the assistant in the Core app on your PC. I can help."),
    ("I am **ChatGPT**.", "I am **Core**."), ("I'm Core, running through Qwen4.", "I'm Core, running through Qwen4."),
    ("I'm Claude's biggest fan.", "I'm Claude's biggest fan."),
])
def test_a_wrong_name_is_put_right(answer, expected):
    assert enforced(answer, "who are you?", Settings(), TODAY)[0] == expected
    assert enforced(answer, "write a dialogue: who are you?", Settings(), TODAY)[0] == answer


def test_a_chosen_name_holds_and_a_role_from_the_user_wins():
    assert enforced("I'm Core.", "what's your name", Settings(assistant_name="Jarvis"), TODAY)[0] == "I'm Jarvis."
    assert enforced("I'm Claude.", "who are you", Settings(system_prompt="You are Claude the gardener."), TODAY)[0] == "I'm Claude."


def test_the_facts_end_the_system_prompt_and_messages_carry_their_time():
    messages = request("Hey", "Hi!", "How old is a person born in 1990?", assistant_name="Jarvis", user_name="Sam", personality="playful", system_prompt="Use SI.")
    system, users = messages[0].content, [m.content for m in messages if m.role == "user"]
    today = datetime.now().strftime("%Y")
    assert system.startswith("You are Jarvis") and "their name is Sam" in system and PERSONALITIES["playful"] in system
    assert system.index("Use SI.") < system.index("Always true.") and len(system) - system.index("Always true.") < 1700 and today in system[-1500:]
    assert all(user.startswith("[") and today in user.split("\n")[0] for user in users) and users[-1].endswith("born in 1990?")
    assert not next(m.content for m in messages if m.role == "assistant").startswith("[")


def test_each_part_can_be_turned_off():
    dates_off = request("Hey", date_awareness=False)
    assert "today is" not in dates_off[0].content and dates_off[-1].content == "Hey" and "Name: you are Core" in dates_off[0].content
    off = request("Hey", core_prompt=False, assistant_name="Jarvis", user_name="Sam", personality="direct")
    assert not any(word in m.content for m in off for word in ("Jarvis", "Sam", "Always true")) and off[-1].content == "Hey"


def test_a_message_keeps_the_same_line():
    sent = datetime(2026, 12, 29, 21, 25, tzinfo=timezone.utc)
    assert stamped("Hi", sent.isoformat()) == stamped("Hi", sent) == f"{stamp(sent)}\nHi" and stamped("Hi", "broken") == "Hi"
    assert "User:" not in always_true(Settings(), "m", TODAY) and RIGHT in always_true(Settings(), "m", TODAY)


def test_names_cannot_break_the_prompt_and_old_profiles_load():
    for name in ("a\nb", "x" * 41, "<system>"):
        with pytest.raises(ValueError):
            Settings(assistant_name=name)
    old = Settings.model_validate_json('{"model":"x","core_prompt":false}')
    assert (old.assistant_name, old.personality, old.date_awareness, old.core_prompt) == ("", "default", True, False)


def test_the_whole_way_through_the_app(tmp_path):
    import httpx
    from fastapi.testclient import TestClient
    from backend.app import create_app
    from test_agent import completed
    from test_core_agent import app, script
    today = datetime.now().astimezone()
    right = f"{today:%A, %B} {today.day}, {today.year}"

    def ask(client, text):
        chat = client.post("/api/conversations").json()["id"]
        client.post(f"/api/conversations/{chat}/generate", json={"content": text}).raise_for_status()
        return client.get(f"/api/conversations/{chat}").json()["messages"][-1]

    # The clock answers without the model, also when the user has instructions of their own.
    def fail(_):
        pytest.fail("The clock needs no model")
    with TestClient(create_app(tmp_path / "clock.db", transport=httpx.MockTransport(fail)), base_url="http://localhost") as client:
        client.put("/api/settings", json=client.get("/api/settings").json() | {"system_prompt": "Be kind."}).raise_for_status()
        assert ask(client, "What the date")["content"] == f"It’s **{right}**."

    # Anything longer reaches the model. A wrong day in its reply does not reach the user, in a Thread chat.
    asked, respond = script(completed(answer="Hi. Today is Thursday, July 9, 2015."))
    with app(tmp_path, respond, context=65536) as api:
        client = getattr(api, "client", api)
        message = ask(client, "Greet me and mention the date")
    assert message["content"] == f"Hi. Today is {right}." and [check["kind"] for check in message["checks"]] == ["facts"]
    sent = [item for item in asked[0]["input"] if isinstance(item.get("content"), str)]
    assert right in json.dumps(asked[0]) and "Always true." in json.dumps(asked[0]) and sent[-1]["content"].startswith(f"[{right}, ")


@pytest.mark.parametrize("text,right", [
    ("45 days from today is Friday, February 13, 2027.", "45 days from today is Friday, February 12, 2027."),
    ("45 days from today (December 29, 2026) is **February 11, 2027**.", "45 days from today (December 29, 2026) is **February 12, 2027**."),
    ("In 45 days, it will be Saturday, February 12, 2027.", "In 45 days, it will be Friday, February 12, 2027."),
])
def test_a_wrong_sum_of_days_is_put_right(text, right):
    day, on = date(2026, 12, 29), Settings(date_awareness=True)
    fixed, changed = enforced(text, "What date is 45 days from today?", on, day)
    assert fixed == right and len(changed) == 1
    assert enforced(right, "What date is 45 days from today?", on, day) == (right, [])
    assert enforced(text, "What date is 45 days from today?", Settings(date_awareness=False), day)[0] == text


@pytest.mark.parametrize("text,asked", [
    ("45 business days from today is Tuesday, March 2, 2027.", "What is 45 business days from today?"),
    ("45 days from today is Tuesday, March 2, 2027.", "Count 45 working days from today."),
    ("Two months and 45 days from today is April 14, 2027.", "What is 2 months and 45 days from today?"),
    ("45 days from today is August 15, 2026.", "Pretend today is July 1, 2026. What is 45 days from today?"),
    ("If 45 days from today is March 1, 2027, the plan slips.", "Check my plan."),
    ("1,045 days from today is November 8, 2029.", "What is 1,045 days from today?"),
])
def test_other_ways_of_counting_stay(text, asked):
    assert enforced(text, asked, Settings(date_awareness=True), date(2026, 12, 29)) == (text, [])
