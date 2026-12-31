"""Core's voice. On Windows it is really spoken, but into a file, so that nothing can be heard."""
import array
import asyncio
import os
import time
import wave

from fastapi.testclient import TestClient
import pytest

from backend.app import create_app
from backend.contracts import ProviderConfig
from backend.store import Store
from backend.voice import SPOKEN, Reader, Sentences, Voice, speakable, voices
from test_workbench import Fake


@pytest.mark.parametrize("text,said", [
    ("**Yes.** See [the docs](https://a.example/x) [2].", "Yes. See the docs ."), ("# Title", "Title"), ("| a | b |\n|---|---|\n| 1 | 2 |", "a, b, 1, 2"), ("Go to https://www.example.com/a?b=1 now", "Go to example.com now"),
    ("```py\nx = 1\n```", "The code is in the chat."), ("Done 🎉", "Done"), ("5 * 3 = 15", "5 times 3 = 15")])
def test_marks_are_not_read_out(text, said):
    assert speakable(text).replace("  ", " ") == said.replace("  ", " ")


def test_sentences_come_as_soon_as_they_are_complete():
    cut, out = Sentences(), []
    for letter in "It costs 3.50 dollars. Dr. Smith said so! 1. First point\n```py\na = 1. \nb = 2\n```\nBye":
        out += cut.add(letter)
    assert out == ["It costs 3.50 dollars.", "Dr. Smith said so!", "1. First point", "The code is in the chat."] and cut.rest() == ["Bye"]


def store(tmp_path):
    made = Store(tmp_path/"core.sqlite3")
    made.initialize(ProviderConfig())
    return made


@pytest.mark.skipif(os.name != "nt" or not voices(), reason="Needs the voices of Windows")
def test_windows_speaks_into_a_file_and_stops(tmp_path):
    async def main():
        voice = Voice(store(tmp_path))
        voice.target = tmp_path/"said.wav"
        await voice.say("Hello there.")
        await voice.say("This is a second sentence.")
        assert voice.speaking and voice.running()
        async with asyncio.timeout(20):
            while voice.speaking:
                await asyncio.sleep(.02)
        await voice.say("one two three " * 400)
        await voice.stop()
        await asyncio.sleep(.3)
        assert not voice.speaking and voice.running()
        voice.child.stdin.close()
        await asyncio.wait_for(voice.child.wait(), 20)
        await voice.release()
    asyncio.run(main())
    with wave.open(str(tmp_path/"said.wav")) as sound:
        samples = array.array("h", sound.readframes(sound.getnframes()))
        assert sound.getnframes() > 22050 and max(samples) > 1000


class Quiet(Voice):
    def __init__(self, made):
        super().__init__(made)
        self.said = []

    async def say(self, text):
        self.said.append(text)

    async def stop(self):
        self.said.append(None)


def test_a_spoken_reply(tmp_path, monkeypatch):
    seen = []

    class Talker(Fake):
        async def stream(self, messages, settings):
            seen.append(messages[0].content)
            async for event in super().stream(messages, settings):
                yield event
    monkeypatch.setattr("backend.voice.Voice", Quiet)
    with TestClient(create_app(tmp_path/"db.sqlite", factory=lambda *_: Talker()), base_url="http://127.0.0.1") as api:
        chat = api.post("/api/conversations").json()["id"]
        api.post(f"/api/conversations/{chat}/generate", json={"content": "Hi", "spoken": True})
        answer = api.get("/api/conversations/" + chat).json()["messages"][-1]["content"]
        said = api.app.state.voice.said
        assert said[0] is None and " ".join(filter(None, said)).split() == answer.split() and SPOKEN in seen[0]
        api.post(f"/api/conversations/{chat}/generate", json={"content": "Hi"})
        assert SPOKEN not in seen[-1] and api.app.state.voice.said == said
        assert api.get("/api/voice/quiet").json() == {"quiet": True}
        assert api.put("/api/voice", json={"voice": "", "rate": 3}).json()["rate"] == 3
        assert api.put("/api/voice", json={"rate": 99}).status_code == 422


def test_an_interrupted_reply_goes_silent(tmp_path):
    async def main():
        voice = Quiet(store(tmp_path))
        reader = Reader(voice)
        event = lambda kind, text=None: type("Event", (), dict(type=kind, text=text))
        await reader.event(event("answer_delta", "One. Two. Th"))
        voice.muted = True
        await reader.event(event("answer_delta", "ree. Four. "))
        assert voice.said == ["One.", "Two."]
    asyncio.run(main())


@pytest.mark.parametrize("piece", ["[", "[](", "\t", "\t|", " ", "| ", "```", "https://", ", ", "* "])
def test_odd_replies_do_not_hold_up_the_voice(piece):
    started = time.perf_counter()
    speakable(piece * 40_000)
    assert time.perf_counter() - started < 2
