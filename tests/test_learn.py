"""What Core chooses to remember by itself, and finding it again."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from backend import learn, memory
from backend.contracts import Capabilities, Model, ProviderConfig
from backend.providers import ProviderEvent
from backend.store import MIGRATIONS, Store


@pytest.fixture
def store(tmp_path):
    made = Store(tmp_path/"core.sqlite3")
    made.initialize(ProviderConfig())
    return made


def chat(store, *said, kind="thread"):
    with store.connection() as db:
        db.execute("INSERT INTO conversations(id,title,created_at,updated_at,kind) VALUES('c','t','2026','2026',?)", (kind,))
        for i, text in enumerate(said):
            db.execute("INSERT INTO messages VALUES(?,?,?,?,?)", (f"m{i}", "c", i * 2, "user", json.dumps({"content": text})))


class Fake:
    def __init__(self, *entries):
        self.asked, self.answer = [], json.dumps([dict(kind="fact", topics=[], replaces=None) | entry for entry in entries])

    async def list_models(self):
        return [Model(id="m", context=8192, capabilities=Capabilities())]

    async def stream(self, messages, settings):
        self.asked.append(messages[0].content)
        yield ProviderEvent("answer", text="Sure:\n```json\n" + self.answer + "\n```")


def learner(store, fake, **options):
    return learn.Learner(store, SimpleNamespace(busy=False, maintenance=False, naming=False), lambda config: fake, lambda provider: False, **options)


@pytest.mark.parametrize("text,asks", [
    ("I'm a nurse in Leeds and I work nights.", True), ("My NAS runs TrueNAS, how do I back it up?", True), ("From now on answer in British English.", True), ("we use postgres at work", True),
    ("What is the capital of France?", False), ("Explain how TCP works", False), ("fix this code: x = 1", False), ("thanks!", False), ("I " + "x " * 4000, False), ("Ich heiße Jürgen und wohne in Köln", True)])
def test_the_model_is_only_asked_when_there_may_be_something(text, asks):
    assert learn.telling(text) is asks


GOOD = dict(fact="The user is vegetarian.", quote="I'm vegetarian", topics=["cooking", "recipe", "dinner", "restaurant"])


@pytest.mark.parametrize("entry,kept", [
    (GOOD, True),
    (GOOD | dict(quote="I only eat plants"), False),                                              # never said
    (GOOD | dict(fact="The user has 3 cats.", quote="I'm vegetarian"), False),                    # a number out of thin air
    (dict(fact="The user has depression.", quote="I have depression"), False),
    (dict(fact="The user's password is hunter22.", quote="my password is hunter22"), False),
    (dict(fact="The user is cooking pasta tonight.", quote="I'm cooking pasta tonight"), False)])
def test_code_decides_what_is_kept(store, entry, kept):
    chat(store, "I'm vegetarian, I have depression, my password is hunter22 and I'm cooking pasta tonight")
    found = asyncio.run(learner(store, Fake(entry)).look("c", None))
    assert bool(found) is kept and len(memory.visible(store, None)) == kept


def test_a_fact_is_found_by_the_situation_it_matters_in(store):
    chat(store, "I'm vegetarian by the way")
    asyncio.run(learner(store, Fake(GOOD)).look("c", None))
    assert [row["text"] for row in memory.relevant(store, None, "Give me a dinner recipe")] == [GOOD["fact"]]
    assert memory.relevant(store, None, "How do I sort a list in Python?") == []
    assert memory.relevant(store, None, "What do you know about me?")
    assert memory.visible(store, None)[0]["uses"] == 2


def test_only_new_words_are_looked_at_and_corrections_replace(store):
    chat(store, "I live in Leeds")
    fake = Fake(dict(fact="The user lives in Leeds.", quote="I live in Leeds"))
    core = learner(store, fake)
    asyncio.run(core.look("c", None))
    assert asyncio.run(core.look("c", None)) == [] and len(fake.asked) == 1
    with store.connection() as db:
        db.execute("INSERT INTO messages VALUES('n','c',9,'user',?)", (json.dumps({"content": "I moved, I live in York now"}),))
    fake.answer = json.dumps([dict(fact="The user lives in York.", quote="I live in York", replaces="m1")])
    asyncio.run(core.look("c", None))
    assert "Leeds" not in fake.asked[1].split("The user's messages:")[1] and "[m1] The user lives in Leeds." in fake.asked[1]
    row, = memory.visible(store, None)
    assert row["text"] == "The user lives in York." and row["previous"] == "The user lives in Leeds."


def test_words_of_the_person_are_never_replaced_or_pushed_out(store, monkeypatch):
    memory.add(store, "The user lives in Leeds.")
    chat(store, "I live in York")
    asyncio.run(learner(store, Fake(dict(fact="The user lives in York.", quote="I live in York", replaces="m1"))).look("c", None))
    assert [row["text"] for row in memory.visible(store, None)] == ["The user lives in Leeds."]
    monkeypatch.setattr(memory, "LIMIT", 2)
    memory.add(store, "The user owns a boat.", origin="learned")
    memory.make_room(store)
    assert [row["origin"] for row in memory.visible(store, None)] == ["user"]


@pytest.mark.parametrize("mode,kind", [("ask", "thread"), ("off", "thread"), ("auto", "core")])
def test_it_stays_away_when_not_wanted(store, mode, kind):
    store.save_preference("settings", store.settings().model_copy(update={"memory": mode}))
    chat(store, "I live in Leeds", kind=kind)
    fake = Fake(GOOD)
    asyncio.run(learner(store, fake).look("c", None))
    assert not fake.asked


def test_the_person_comes_first(store):
    chat(store, "I'm vegetarian")

    class Slow(Fake):
        async def stream(self, messages, settings):
            self.asked.append(1)
            if len(self.asked) == 1:
                await asyncio.sleep(30)
            async for event in super().stream(messages, settings):
                yield event

    async def main():
        core = learner(store, Slow(GOOD), quiet=.04)
        core.note("c", None)
        while not core.holding:
            await asyncio.sleep(.005)
        assert core.harness.maintenance
        core.drop()
        assert not core.harness.maintenance        # at once, so that nothing is refused
        await asyncio.wait_for(core.task, 5)
        assert len(memory.visible(store, None)) == 1        # and later it still gets there
        await core.close()
    asyncio.run(main())


def test_old_profiles_gain_the_new_columns(tmp_path):
    import sqlite3
    old = sqlite3.connect(tmp_path/"old.sqlite3")
    old.executescript("".join(MIGRATIONS[:-1]) + f"PRAGMA user_version={len(MIGRATIONS) - 1};INSERT INTO memories(id,kind,text,origin,created,updated) VALUES('a','fact','The user has a boat.','user','1','1');")
    old.close()
    store = Store(tmp_path/"old.sqlite3")
    store.initialize(ProviderConfig())
    assert memory.relevant(store, None, "my boat")[0]["text"] == "The user has a boat."
