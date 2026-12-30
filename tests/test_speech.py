"""Dictation and helper processes. The last test uses the real recogniser when CORE_SPEECH names an installed folder."""
import asyncio
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_images import engine

from backend import resources, speech as speech_module
from backend.app import create_app
from backend.contracts import AppError, ProviderConfig
from backend.speech import PACKS, TERMS, Speech, SpeechSettings
from backend.speech_worker import spell, vocabulary
from backend.store import Store

FAKE = '''
import json, sys
def say(event, **more): print(json.dumps(dict(event=event, **more)), flush=True)
say("ready", took=0.1)
for line in sys.stdin:
    do = json.loads(line)["do"]
    if do == "record": say("listening", device=""); say("level", value=.4); say("partial", text="open the"); say("phrase", text="Open the file.", at=0, changes=[])
    elif do == "stop": say("finishing"); say("final", text="Open the file.", changes=[], note="")
    elif do == "cancel": say("cancelled")
    elif do == "transcribe": say("phrase", text="First point.", at=1.2, changes=[]); say("phrase", text="Second point.", at=75.0, changes=[]); say("final", text="", changes=[], note="")
'''


@pytest.fixture
def service(tmp_path, monkeypatch):
    """The real service with a stand-in recogniser process."""
    store = Store(tmp_path / "core.db")
    store.initialize(ProviderConfig())
    found = Speech(store)
    script = tmp_path / "speech_worker.py"
    script.write_text(FAKE, encoding="utf-8")
    monkeypatch.setattr(speech_module, "__file__", str(tmp_path / "speech.py"))
    monkeypatch.setattr(found, "installed", lambda: True)
    monkeypatch.setattr(resources, "memory", lambda: (32 * resources.GB, 16 * resources.GB))
    return found


def test_terms_get_the_persons_spelling_and_ordinary_words_do_not():
    _, heard = vocabulary(TERMS)
    text, changes = spell("Run quen on poly strata with rock m and hip.", heard)
    assert text == "Run Qwen on PolyStrata with ROCm and HIP."
    assert ["poly strata", "PolyStrata"] in changes and len(changes) == 4
    for plain in ("My hip hurts after the walk.", "Do not delete the files.", "The queen and king left."):
        assert spell(plain, heard) == (plain, [])


def test_terms_never_join_across_a_sentence_and_bad_lines_are_ignored():
    terms, heard = vocabulary(["PolyStrata", "", "x" * 80, "PolyStrata", "IQ4_XS = i q four x s"])
    assert terms == ["PolyStrata", "IQ4_XS"]
    assert spell("We saw poly. Strata formed.", heard)[0] == "We saw poly. Strata formed."
    assert spell("Use IQ four XS here", heard)[0] == "Use IQ4_XS here"


async def follow(service, order):
    events = []
    async for event in service.record():
        events.append(event)
        if event["event"] == "phrase":
            assert service.recording and service.busy()
            await service.order(order)
    return [event["event"] for event in events], events[-1]


def test_dictation_finishes_cancels_and_restarts(service):
    async def go():
        kinds, last = await follow(service, "stop")
        assert kinds == ["loading", "listening", "level", "partial", "phrase", "finishing", "final"] and last["text"] == "Open the file."
        kinds, last = await follow(service, "cancel")
        assert kinds[-1] == "cancelled" and "loading" not in kinds
        # The window closes while someone speaks.
        stream = service.record()
        assert (await anext(stream))["event"] == "listening"
        await stream.aclose()
        assert not service.recording and not service.busy()
        # The recogniser dies. The next dictation starts a new one.
        service.child.kill()
        await service.child.wait()
        assert (await follow(service, "stop"))[0][-1] == "final"
        await service.release()
    asyncio.run(go())


def test_recordings_become_text_with_times(service):
    from backend.files import understand

    async def go():
        found = await understand("meeting.wav", b"RIFF", service)
        await service.release()
        return found
    found = asyncio.run(go())
    assert found["text"] == "[0:01] First point.\n[1:15] Second point.\n" and found["places"][1][0] == "1:15" and "mishear" in found["note"]
    with pytest.raises(AppError, match="Settings"):
        asyncio.run(understand("meeting.wav", b"RIFF"))
    with pytest.raises(AppError, match="WAV"):
        asyncio.run(understand("song.mp3", b"ID3"))


def test_idle_helpers_stop_and_busy_ones_do_not(service, monkeypatch):
    async def go():
        parts = resources.Resources()
        parts.add(service)
        await follow(service, "stop")
        await parts.sweep()
        assert service.running() and parts.report()["parts"][0]["memory"] > 0
        monkeypatch.setattr(resources, "memory", lambda: (32 * resources.GB, resources.GB))
        async with service.lock:
            await parts.sweep()
            assert service.running(), "a part in use stays"
        await parts.sweep()
        assert not service.running(), "memory pressure stops idle parts"
        events = [event async for event in service.record()]
        assert "not enough free memory" in events[-1]["text"]
        monkeypatch.setattr(resources, "memory", lambda: (32 * resources.GB, 16 * resources.GB))
        await follow(service, "stop")
        service.touched -= 301
        await parts.sweep()
        assert not service.running(), "five idle minutes stop it"
    asyncio.run(go())


def test_download_is_checked_and_only_named_files_are_kept(tmp_path):
    import io
    import tarfile
    store = Store(tmp_path / "core.db")
    store.initialize(ProviderConfig())
    found = Speech(store)
    assert not found.installed() and found.status()["state"] in ("missing", "unsupported")
    bundle = tmp_path / "download.part"
    with tarfile.open(bundle, "w:bz2") as archive:
        for name in ("pack/../../escape.dll", "pack/bin/evil.exe", "pack/model.onnx"):
            member = tarfile.TarInfo(name)
            member.size = 3
            archive.addfile(member, io.BytesIO(b"abc"))
    pack = speech_module.Pack("https://example.com/a.tar.bz2", 1, "", "model", ("model.onnx",))
    found.unpack(pack, bundle)
    assert [f.name for f in (found.root / "model").iterdir()] == ["model.onnx"] and not list(tmp_path.rglob("e*.*l*"))
    with pytest.raises(ValueError):
        found.unpack(speech_module.Pack("https://example.com/a.tar.bz2", 1, "", "model", ("other.onnx",)), bundle)
    assert (found.root / "model" / "model.onnx").is_file(), "a bad archive leaves the installed copy alone"
    assert all(len(p.sha256) == 64 and p.url.startswith("https://github.com/k2-fsa/sherpa-onnx/") for p in PACKS)


def test_routes_and_settings(tmp_path):
    with TestClient(create_app(tmp_path / "core.db", transport=engine([])), base_url="http://127.0.0.1") as client:
        assert client.get("/api/speech").json()["total"] == sum(pack.size for pack in PACKS)
        assert client.post("/api/speech/record").status_code == 409
        value = dict(device="Desk", vocabulary=["Nimbus = nim bus"])
        assert client.put("/api/speech/settings", json=value).status_code == 200
        shown = client.get("/api/speech/settings").json()
        assert shown["device"] == "Desk" and shown["vocabulary"] == value["vocabulary"] and isinstance(shown["devices"], list)
        assert client.put("/api/speech/settings", json=dict(device="", vocabulary=["x"] * 301)).status_code == 422
        assert client.get("/api/resources").json()["parts"][0]["running"] is False


@pytest.mark.skipif(not os.environ.get("CORE_SPEECH"), reason="needs the installed speech model")
def test_real_recogniser_reads_a_recording(tmp_path, monkeypatch):
    store = Store(tmp_path / "core.db")
    store.initialize(ProviderConfig())
    found = Speech(store)
    found.root = Path(os.environ["CORE_SPEECH"])
    sample = Path(os.environ["CORE_SPEECH_SAMPLE"])

    async def go():
        value = await found.transcribe(sample.read_bytes())
        await found.release()
        return value
    value = asyncio.run(go())
    print(json.dumps(value))
    assert value["phrases"] and value["text"]


def test_a_clipped_stop_is_still_a_stop():
    """The detector starts late. The sound before it belongs to a spoken order."""
    import array
    from backend.speech_worker import Phrases, RATE

    class Recogniser:
        api, asked = None, []

        def detector(self, orders):
            assert orders

        def text(self, sound, terms):
            self.asked.append((len(sound), tuple(terms)))
            return self.says(terms)
    r = Recogniser()
    p = Phrases(r, ["Qwen"], orders=True)
    p.past, p.gone = array.array("f", bytes(4 * 5 * RATE)), 2 * RATE
    r.says = lambda terms: "Stop." if "stop" in terms else "Job."
    assert p.order(4 * RATE, RATE // 3) == "Stop."
    assert r.asked[0][0] == RATE // 3 + int(.35 * RATE)
    r.says = lambda terms: "Yes."
    assert p.order(4 * RATE, RATE // 3) == "Yes."
    # A whole sentence is read once, and sound that is gone is no reason to fail.
    r.asked.clear()
    assert p.order(4 * RATE, 2 * RATE) == "Yes." and len(r.asked) == 1
    assert p.order(0, RATE) is None


def test_a_real_microphone_comes_before_a_webcam():
    from backend.speech_worker import best
    names = ["Microphone (USB 2.0 Camera)", "CABLE Output (VB-Audio Virtual ", "Microphone (fifine Microphone)", "Headset"]
    assert best(names, "", names[0]) == names[2] and best(names, "gone", names[0]) == names[2]
    assert best(names, "Headset", names[0]) == "Headset" and best(names, "", "Headset") == "Headset"
    assert best(names, names[0], "Headset") == names[0]
    assert best(names[:2], "", names[0]) == names[0] and best(names, "", "") == names[2]


def test_an_order_with_a_pause_stays_one_order(monkeypatch):
    import array
    from backend import speech_worker as w
    said = []
    monkeypatch.setattr(w, "emit", lambda kind, **fields: said.append((kind, fields["text"])))

    class Recogniser:
        api = None

        def detector(self, orders):
            return 1

        def text(self, sound, terms):
            return "Open Brave and look for cards." if len(sound) > 3 * w.RATE else "Open Brave and"
    p = w.Phrases(Recogniser(), [], orders=True)
    p.past = array.array("f", bytes(4 * 20 * w.RATE))
    p.gather("Open Brave and", 1 * w.RATE, 1 * w.RATE)
    p.gather("Look for cards.", 3 * w.RATE, 2 * w.RATE)
    assert said == [("partial", "Open Brave and"), ("partial", "Open Brave and look for cards.")]
    p.deliver()
    assert said[-1] == ("phrase", "Open Brave and look for cards.") and not p.said
    # A stop waits for nothing, not even in the middle of an order.
    p.gather("Write to", 6 * w.RATE, w.RATE)
    p.gather("Stop.", 8 * w.RATE, w.RATE)
    assert said[-1] == ("phrase", "Stop.") and not p.said
    assert w.DANGLING.search("Open Brave and.") and w.DANGLING.search("No, wait.") and not w.DANGLING.search("Open the first result.")
