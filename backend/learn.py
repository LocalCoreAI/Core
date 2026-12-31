"""Chooses what is worth remembering after a chat has gone quiet, so that it neither slows a reply nor depends on the model thinking of it.

The model proposes. Code decides: a fact needs the user's own words as proof, must be new, lasting and harmless, and there is a small limit."""
import asyncio
import json
import re
from contextlib import aclosing
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from . import memory
from .contracts import AppError, Contract, PromptMessage, Settings

QUIET = 25.0          # seconds without work before Core looks back at a chat
MOST = 3              # facts from one look
WINDOW = 9000         # characters of the user's words that are looked at

ABOUT_ME = re.compile(r"\b(?:i|i'm|i’m|im|my|mine|me|we|we're|our|us|call me|myself)\b", re.I)
LASTS = re.compile(
    r"\b(?:i am|i'm|i’m|im|we are|we're|my name|call me|i (?:\w+ ){0,2}(?:live|work|study|use|run|have|own|prefer|like|love|hate|need|want you|speak|play|build|make|moved|started|switched|bought|got|drive|teach|usually|always|never|can't|cannot|don't)|"
    r"my (?:\w+ ){1,4}(?:is|are|has|uses|runs|was)|our (?:\w+ ){1,4}(?:is|are|has|uses|runs)|we (?:use|have|run|are|build|always|never|prefer|deploy|decided)|from now on|always|never|in future|every time|for my)\b", re.I)
ENGLISH = re.compile(r"\b(?:the|is|are|to|and|of|what|how|why|can|do|you|please|this|that|it)\b", re.I)
# Kept only when the person asks for it in so many words.
PRIVATE = re.compile(
    r"\b(?:diagnos\w*|depress\w*|anxiety|adhd|autis\w*|hiv|cancer|pregnan\w*|medicat\w*|therap(?:y|ist)|disorder|disease|illness|addict\w*|suicid\w*|religio\w*|christian|muslim|jewish|hindu|atheist|"
    r"gay|lesbian|bisexual|transgender|sexual\w*|republican|democrat|voted?|political\w*|ethnic\w*|immigra\w*|criminal|arrested|convicted|debt|bankrupt\w*|salary|divorc\w*|home address)\b", re.I)
PASSING = re.compile(r"\b(?:today|tonight|tomorrow|yesterday|right now|currently|this (?:morning|week|evening)|asked|is asking|wants to know|wondered|requested|is trying|is looking for)\b", re.I)


def telling(text: str) -> bool:
    """Whether a message may say something lasting about the person. Most do not, and then the model is not asked at all."""
    if len(text) > 6000 or not text.strip():
        return False        # pasted material, not talk
    if not ENGLISH.search(text) and not text.isascii():
        return len(text) > 12        # another language: let the model decide
    return bool(ABOUT_ME.search(text) and LASTS.search(text) or re.search(r"\b(?:from now on|always|never)\b", text, re.I) and len(text) < 600)


class Learned(Contract):
    fact: Annotated[str, Field(min_length=4, max_length=memory.LENGTH)]
    quote: Annotated[str, Field(min_length=3, max_length=400)]
    kind: Literal["fact", "preference"] = "fact"
    topics: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=12)
    replaces: str | None = None


ASK = """Look back at what the user wrote in this chat and pick what would still help in a new chat weeks from now: who they are, their setup, their projects, the people and tools they mention often, and how they like answers.
Most chats hold nothing like that. Then answer [].
Leave out: what they only asked about, one-time tasks, passing states, guesses, anything only the assistant, a file or the web said, health, beliefs, money and secrets.
Answer with only a JSON list of at most 3 entries:
[{"fact": "one self-contained sentence in the third person, such as: The user runs a bakery in Leeds.", "quote": "the exact words of the user that say so", "kind": "fact, or preference if it is about how every answer should be", "topics": ["5 to 8 everyday words for situations where this matters"], "replaces": "label of the saved memory it corrects, or null"}]"""


def ask(said: list[str] | None, known: list[dict]) -> str:
    saved = "\n".join(f"[m{i}] {row['text']}" for i, row in enumerate(known, 1)) or "(nothing)"
    words = "" if said is None else "\n\nThe user's messages:\n" + "\n---\n".join(said)
    return f"{ASK}\n\nAlready saved, so do not repeat it:\n{saved}{words}"


def plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def parse(answer: str) -> list[Learned]:
    start, end = answer.find("["), answer.rfind("]")
    try:
        rows = json.loads(answer[start:end + 1]) if 0 <= start < end else []
    except ValueError:
        return []
    out = []
    for row in rows if isinstance(rows, list) else ():
        try:
            out.append(Learned.model_validate({key: row[key] for key in Learned.model_fields if key in row}))
        except (ValidationError, TypeError):
            continue
    return out[:MOST]


def fitting(item: Learned, said: list[str]) -> bool:
    """The user must really have said it, and it must be fit to keep."""
    quote = plain(item.quote)
    if len(quote) < 3 or not any(quote in plain(text) for text in said):
        return False
    if memory.sensitive(item.fact) or memory.sensitive(item.quote) or PRIVATE.search(item.fact) or PRIVATE.search(item.quote) or PASSING.search(item.fact):
        return False
    # Every number and name in the fact must come from the user too.
    words = plain(" ".join(said)).split()
    return all(token.casefold() in words for token in re.findall(r"\b\w*\d\w*\b", item.fact))


def keep(store, project, items: list[Learned], said: list[str], known: list[dict], chat: str) -> list[str]:
    done = []
    for item in items:
        if not fitting(item, said):
            continue
        text, number = memory.tidy(item.fact), re.sub(r"\D", "", item.replaces or "")
        topics = " ".join(dict.fromkeys(word.casefold() for topic in item.topics for word in re.findall(r"\w+", topic)))[:200]
        rows = memory.visible(store, project)
        near, same = memory.similar(text, rows)
        if same:
            continue
        old = known[int(number) - 1] if number and 1 <= int(number) <= len(known) else None
        if old and near and near["id"] != old["id"]:
            old = None
        try:
            if old:
                # What the person wrote or changed by hand is theirs. Only what Core saved by itself is replaced.
                if old["origin"] == "user":
                    continue
                memory.change(store, old["id"], text, chat=chat, topics=topics)
            elif near:
                continue        # too close to something saved, and not marked as its correction
            else:
                memory.make_room(store)
                memory.add(store, text, project=project, kind=item.kind, origin="learned", chat=chat, topics=topics)
        except AppError:
            continue
        done.append(text)
    return done


class Learner:
    def __init__(self, store, harness, provider_for, keeps, quiet=QUIET):
        self.store, self.harness, self.provider_for, self.keeps, self.quiet = store, harness, provider_for, keeps, quiet
        self.waiting: dict[str, tuple | None] = {}
        self.seen: dict[str, int] = {}
        self.task = self.work = None
        self.holding = False

    def note(self, chat: str, sent):
        """A reply is finished. Core comes back to this chat when nothing else is going on."""
        self.waiting.pop(chat, None)
        self.waiting[chat] = sent
        while len(self.waiting) > 8:
            self.waiting.pop(next(iter(self.waiting)))
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run())

    async def run(self):
        calm = 0.0
        step = min(1.0, self.quiet / 4)
        while self.waiting:
            await asyncio.sleep(step)
            calm = 0.0 if self.harness.busy else calm + step
            if calm < self.quiet:
                continue
            chat = next(iter(self.waiting))
            self.work = asyncio.create_task(self.look(chat, self.waiting[chat]))
            try:
                await asyncio.wait_for(self.work, 90)
                self.waiting.pop(chat, None)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
            except Exception:
                self.waiting.pop(chat, None)        # a later message brings it back
            finally:
                self.work = None
            calm = 0.0

    def drop(self):
        """The person wants something. That comes first, and Core looks back later."""
        if self.holding:
            self.release()
            self.work.cancel()

    def release(self):
        if self.holding:
            self.holding = self.harness.maintenance = self.harness.naming = False

    async def give_way(self):
        self.drop()
        if self.work and not self.work.done():
            self.work.cancel()
            await asyncio.gather(self.work, return_exceptions=True)

    async def close(self):
        await self.give_way()
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    def words(self, chat: str) -> tuple[list[str], int, str | None]:
        """What the user wrote since the last look, the newest place, and the project."""
        with self.store.connection() as db:
            row = db.execute("SELECT project_id, kind FROM conversations WHERE id=?", (chat,)).fetchone()
            if row is None or row["kind"] != "thread":
                return [], 0, None
            found = db.execute("SELECT position, json_extract(document,'$.content') said FROM messages WHERE conversation_id=? AND role='user' AND position>? ORDER BY position",
                               (chat, self.seen.get(chat, -1))).fetchall()
        said, size = [], 0
        for item in reversed(found):
            size += len(item["said"] or "")
            if size > WINDOW:
                break
            said.insert(0, item["said"] or "")
        return said, found[-1]["position"] if found else 0, row["project_id"]

    async def look(self, chat: str, sent) -> list[str]:
        settings = self.store.settings()
        if settings.memory != "auto":
            return []
        said, place, project = self.words(chat)
        said = [text for text in said if telling(text)]
        if not said:
            return []
        known = memory.relevant(self.store, project, " ".join(said), count=False)
        # A correction often shares few words with what it corrects, so the newest ones are shown as well.
        known += [row for row in memory.visible(self.store, project)[:30] if row not in known]
        provider = self.provider_for(self.store.provider())
        self.holding = self.harness.maintenance = self.harness.naming = True
        try:
            answer = ""
            if sent and self.keeps(provider) and sent[2].model == settings.model:
                # Goes on from the chat that the engine still knows. A request of its own would push it out.
                _, items, chosen, tools = sent
                chosen = chosen.model_copy(update={"max_tokens": 700, "temperature": .2} | ({"reasoning_budget_tokens": 160} if chosen.reasoning != "instant" else {}))
                stream = provider.stream_with_tools([*items, PromptMessage(role="user", content=ask(None, known))], chosen, tools, allow_calls=True)
            else:
                models = await provider.list_models()
                model = next((m for m in models if m.id == settings.model), next(iter(models), None))
                if model is None:
                    return []
                chosen = Settings(model=model.id, max_tokens=2000, temperature=.2, reasoning="instant" if "instant" in model.capabilities.reasoning else "default")
                stream = provider.stream([PromptMessage(role="user", content=ask(said, known))], chosen)
            async with aclosing(stream) as events:
                async for event in events:
                    if event.type == "answer":
                        answer += event.text or ""
            self.seen[chat] = place
            return keep(self.store, project, parse(answer), said, known, chat)
        finally:
            self.release()
