"""Turns speech into text on the processor, in its own process, so that a fault or a large model never touches the rest of Core.

Reads one JSON command per line on stdin and writes one JSON event per line. The sound stays in memory and is dropped after
each phrase. Nothing is saved or sent anywhere. Usage: speech_worker.py RUNTIME_FOLDER MODEL_FOLDER VAD_MODEL [THREADS]"""
import array
import base64
import ctypes as c
import json
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time

RATE = 16000
BLOCK = 1600                    # 100 ms
PAUSE, LONGEST = .7, 18.0       # seconds of silence that end a phrase, and the longest phrase
PARTIAL_EVERY = .6
ORDER_PAUSE = .4                 # shorter for spoken orders: what comes after a pause joins what was said before it
LEAD = .35                      # seconds before a phrase that a command keeps. The detector is late for a soft first sound.
SHORT = 1.0                     # up to this many seconds, a phrase may be nothing but "stop"


HOLD, OPEN_HOLD = 1.0, 1.9      # seconds of silence that end a spoken order, and one that sounds unfinished
LONG_ORDER = 6.0                # seconds after which a spoken order ends at its next pause
SPAN = 30.0                     # the longest order that is read again as a whole
STOPS = re.compile(r"\bstop", re.I)
# Said alone, these are an order of their own and must not wait.
QUICK = re.compile(r"\W*(?:(?:please|okay|ok|no|yes|yeah|pilot)\W+)*(?:stop|cancel|yes|yeah|yep|no|nope|okay|ok|sure|allow|go ahead|do it|stop (?:it|that|now))\W*", re.I)
# Nobody ends a sentence with these. More is coming.
DANGLING = re.compile(r"\b(?:n|'n|and|or|but|the|a|an|to|then|so|um|uh|like|with|for|because|of|in|on|at|my|if|when|that|is|i|you|it's|also|go|wait|actually|hold on)\W*$|[,;:]\s*$", re.I)


def emit(kind, **fields):
    sys.stdout.write(json.dumps({"event": kind, **fields}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


# Vocabulary ------------------------------------------------------------------------------------------------------

DIGITS = dict(zero="0", one="1", two="2", three="3", four="4", five="5", six="6", seven="7", eight="8", nine="9")


def letters(text):
    """What is left of a term when spacing, case and punctuation do not count."""
    words = re.findall(r"[^\W_]+", text.lower())
    return "".join(DIGITS.get(word, word) for word in words)


def vocabulary(lines):
    """`Term` or `Term = how it may be heard, another way`. Returns the terms and a table from heard letters to the term."""
    terms, heard = [], {}
    for line in lines:
        term, _, spoken = line.partition("=")
        term = " ".join(term.split())
        if not term or len(term) > 60 or term in terms:
            continue
        terms.append(term)
        for form in (term, *spoken.split(",")):
            if len(letters(form)) >= 2:
                heard.setdefault(letters(form), term)
    return terms[:300], heard


# Names that are also everyday words. They only get their special spelling next to another known term.
ORDINARY = frozenset("hip core swift rust go metal node react cursor arc flash edge word excel teams spark apple ram ray bun next express".split())


def spell(text, heard):
    """Write known terms the way the person spells them. Only the spelling of the same letters, or of a form the person
    listed, changes. Every change is reported."""
    if not heard:
        return text, []
    words = list(re.finditer(r"[^\W_]+(?:['’_.-][^\W_]+)*", text))
    technical = any(letters(text[a.start():b.end()]) in heard and letters(text[a.start():b.end()]) not in ORDINARY
                    for i, a in enumerate(words) for b in words[i:i + 5])
    out, at, changes, i = [], 0, [], 0
    while i < len(words):
        for size in range(min(5, len(words) - i), 0, -1):
            first, last = words[i], words[i + size - 1]
            raw = text[first.start():last.end()]
            term = heard.get(letters(raw))
            if term is None or re.search(r"[.!?;:,\n]\s", raw):
                continue
            if raw != term and (technical or raw.lower() not in ORDINARY):
                out += [text[at:first.start()], term]
                at = last.end()
                changes.append([raw, term])
            i += size - 1
            break
        i += 1
    return "".join(out) + text[at:], changes


# Recogniser ------------------------------------------------------------------------------------------------------

class Runtime:
    """The few calls Core needs from sherpa-onnx 2.0. Offsets come from its C header, for 64-bit Windows."""
    VERSION = "2.0."
    CONFIG, VAD = 640, 88

    def __init__(self, folder):
        os.add_dll_directory(str(folder))
        self.lib = lib = c.CDLL(str(Path(folder) / "sherpa-onnx-c-api.dll"))

        def function(name, result, *arguments):
            call = getattr(lib, "SherpaOnnx" + name)
            call.restype, call.argtypes = result, arguments
            return call
        p, i, f, s = c.c_void_p, c.c_int32, c.POINTER(c.c_float), c.c_char_p
        version = function("GetVersionStr", s)().decode()
        if not version.startswith(self.VERSION) or c.sizeof(p) != 8:
            raise RuntimeError(f"Unsupported speech runtime {version}")
        self.create = function("CreateOfflineRecognizer", p, p)
        self.stream = function("CreateOfflineStream", p, p)
        self.stream_with = function("CreateOfflineStreamWithHotwords", p, p, s)
        self.accept = function("AcceptWaveformOffline", None, p, i, f, i)
        self.decode = function("DecodeOfflineStream", None, p, p)
        self.result = function("GetOfflineStreamResultAsJson", p, p)
        self.free_result = function("DestroyOfflineStreamResultJson", None, p)
        self.free_stream = function("DestroyOfflineStream", None, p)
        self.vad_create = function("CreateVoiceActivityDetector", p, p, c.c_float)
        self.vad_accept = function("VoiceActivityDetectorAcceptWaveform", None, p, f, i)
        self.vad_empty = function("VoiceActivityDetectorEmpty", i, p)
        self.vad_speaking = function("VoiceActivityDetectorDetected", i, p)
        self.vad_front = function("VoiceActivityDetectorFront", p, p)
        self.vad_free = function("DestroySpeechSegment", None, p)
        self.vad_pop = function("VoiceActivityDetectorPop", None, p)
        self.vad_flush = function("VoiceActivityDetectorFlush", None, p)
        self.vad_destroy = function("DestroyVoiceActivityDetector", None, p)
        self.keep = []

    def config(self, size, fields):
        data = c.create_string_buffer(size)
        for offset, value in fields.items():
            if isinstance(value, str):
                text = c.create_string_buffer(value.encode())
                self.keep.append(text)
                c.c_uint64.from_buffer(data, offset).value = c.addressof(text)
            else:
                (c.c_float if isinstance(value, float) else c.c_int32).from_buffer(data, offset).value = value
        return data


class Recogniser:
    def __init__(self, runtime, model, vad, threads=4):
        self.api, self.vad_model = Runtime(runtime), str(vad)
        model = Path(model)
        fields = {0: RATE, 4: 80, 112: threads, 120: "cpu", 552: 4, 568: 1.8}
        whisper = next(model.glob("*-encoder.int8.onnx"), None)
        if whisper:
            name = whisper.name.removesuffix("-encoder.int8.onnx")
            fields |= {48: str(whisper), 56: str(model / f"{name}-decoder.int8.onnx"), 64: "en", 72: "transcribe", 80: -1,
                       104: str(model / f"{name}-tokens.txt"), 544: "greedy_search"}
        else:
            self.pieces = model / "bpe.vocab"
            fields |= {8: str(model / "encoder.int8.onnx"), 16: str(model / "decoder.int8.onnx"), 24: str(model / "joiner.int8.onnx"),
                       104: str(model / "tokens.txt"), 128: "nemo_transducer"}
            fields |= {136: "bpe", 144: str(self.pieces), 544: "modified_beam_search"} if self.pieces.is_file() else {544: "greedy_search"}
        # One term the model has no letters for would switch off the hints for all terms.
        self.alphabet = {ch for line in self.pieces.read_text(encoding="utf-8").splitlines() for ch in line.split("\t")[0] if len(line.split("\t")[0]) == 1} if fields[544] == "modified_beam_search" else set()
        self.biased = fields[544] == "modified_beam_search"
        self.handle = self.api.create(self.api.config(Runtime.CONFIG, fields))
        if not self.handle:
            raise RuntimeError("The speech model could not be loaded.")

    def text(self, samples, terms=()):
        """`samples` is a ctypes float array."""
        terms = [term for term in terms if self.biased and set(term.replace(" ", "")) <= self.alphabet]
        api = self.api
        stream = api.stream_with(self.handle, "/".join(terms).encode()) if terms else api.stream(self.handle)
        if not stream:
            stream = api.stream(self.handle)
        try:
            api.accept(stream, RATE, samples, len(samples))
            api.decode(self.handle, stream)
            raw = api.result(stream)
            found = json.loads(c.string_at(raw).decode("utf-8", "replace"))
            api.free_result(raw)
            return found.get("text", "").strip()
        finally:
            api.free_stream(stream)

    def detector(self, orders=False):
        # A quick "stop" lasts about 0.15 s.
        fields = {0: self.vad_model, 8: .3 if orders else .5, 12: ORDER_PAUSE if orders else PAUSE, 16: .1 if orders else .2, 20: 512, 24: LONGEST, 32: RATE, 36: 1, 40: "cpu"}
        handle = self.api.vad_create(self.api.config(Runtime.VAD, fields), 60.0)
        if not handle:
            raise RuntimeError("The speech detector could not be loaded.")
        return handle


class Phrases:
    """Feeds sound in and gets phrases out: text while someone speaks, and the settled text after each pause."""

    def __init__(self, recogniser, lines, live=True, orders=False):
        self.r, self.api, self.live = recogniser, recogniser.api, live
        # Spoken orders are short. "Stop" without its first sound is "top" or "job", so more of the sound is kept for them.
        self.orders, self.past, self.gone = orders, array.array("f"), 0
        self.terms, self.heard = vocabulary(lines)
        self.vad = recogniser.detector(orders)
        self.tail = array.array("f")
        self.recent = array.array("f")
        self.shown, self.changes, self.text = 0.0, [], []
        self.cost = 0.0
        self.said, self.begun, self.until = "", 0, 0      # an order that may go on after a short pause

    def close(self):
        if self.vad:
            self.api.vad_destroy(self.vad)
            self.vad = None

    def feed(self, samples):
        self.tail.extend(samples)
        whole = len(self.tail) // 512 * 512
        block = self.tail[:whole]
        del self.tail[:whole]
        # The detector decides once per call, so it must get exactly one window at a time.
        for start in range(0, whole, 512):
            self.api.vad_accept(self.vad, (c.c_float * 512).from_buffer_copy(block[start:start + 512]), 512)
        self.recent.extend(block)
        if self.orders:
            self.past.extend(block)
            if (extra := len(self.past) - int(RATE * (SPAN + LONGEST + 6))) > 0:
                del self.past[:extra]
                self.gone += extra
        if not self.api.vad_speaking(self.vad):
            # Keep a little sound from before the first word, so that it is not cut in half.
            del self.recent[:-RATE // 2]
        self.settle()
        if self.said and not self.api.vad_speaking(self.vad):
            silence = (self.gone + len(self.past) - self.until) / RATE
            if silence >= (OPEN_HOLD if DANGLING.search(self.said) else HOLD):
                self.deliver()
        now = time.monotonic()
        if self.live and self.api.vad_speaking(self.vad) and len(self.recent) > RATE * .7 and now - self.shown > max(PARTIAL_EVERY, self.cost * 2):
            sound = (c.c_float * len(self.recent)).from_buffer_copy(self.recent)
            text = spell(self.r.text(sound, self.terms), self.heard)[0]
            self.shown = time.monotonic()
            self.cost = self.shown - now
            if text:
                emit("partial", text=f"{self.said} {text}".strip())

    def settle(self):
        while not self.api.vad_empty(self.vad):
            segment = self.api.vad_front(self.vad)
            begins, count = c.c_int32.from_address(segment).value, c.c_int32.from_address(segment + 16).value
            source = c.c_void_p.from_address(segment + 8).value
            sound = (c.c_float * count).from_buffer_copy(c.string_at(source, count * 4))
            self.api.vad_free(segment)
            self.api.vad_pop(self.vad)
            started = time.monotonic()
            if self.orders and (order := self.order(begins, count)) is not None:
                self.recent = array.array("f")
                self.gather(order, begins, count)
                continue
            else:
                text, changes = spell(self.r.text(sound, self.terms), self.heard)
            self.recent = array.array("f")
            if text:
                self.text.append(text)
                self.changes += changes
                emit("phrase", text=text, changes=changes, at=round(begins / RATE, 1), seconds=round(count / RATE, 2), took=round(time.monotonic() - started, 3))

    def gather(self, text, begins, count):
        """People pause in the middle of a sentence. An order is over after a longer silence, and is then read as a whole."""
        if not text:
            return
        if QUICK.fullmatch(text) and (not self.said or STOPS.search(text)):
            self.said = text
            self.begun, self.until = begins, begins + count
            return self.deliver()
        first = self.begun if self.said else begins
        whole = begins + count - first
        if self.said:
            again = self.order(first, whole) if whole <= SPAN * RATE else None
            text = again or f"{self.said} {text}"
        self.said, self.begun, self.until = text, first, begins + count
        if whole > LONG_ORDER * RATE and not DANGLING.search(text):
            # With voices or music around, it never gets really quiet. The first pause has to do then.
            return self.deliver()
        # Pilot may think about it already. If more comes, it hears the whole.
        emit("partial", text=text, settled=True)

    def deliver(self):
        text, self.said = self.said, ""
        self.text.append(text)
        emit("phrase", text=text, changes=[], at=round(self.begun / RATE, 1), seconds=round((self.until - self.begun) / RATE, 2), took=0)

    def order(self, begins, count):
        """The phrase with the sound just before it. None when that sound is no longer there."""
        def cut(lead):
            part = self.past[max(0, begins - self.gone - int(lead * RATE)):max(0, begins - self.gone + count)]
            return (c.c_float * len(part)).from_buffer_copy(part) if len(part) >= count else None
        sound = cut(LEAD)
        if sound is None:
            return None
        text = spell(self.r.text(sound, self.terms), self.heard)[0]
        if count <= SHORT * RATE and not STOPS.search(text):
            # Missing a stop is worse than hearing one too many.
            for lead, terms in ((LEAD, ["stop", "Stop"]), (.15, ["stop", "Stop"])):
                again = cut(lead)
                if again is not None and STOPS.search(self.r.text(again, terms)):
                    return "Stop."
        return text

    def finish(self):
        if self.tail:
            rest = (c.c_float * 512)(*self.tail)
            self.api.vad_accept(self.vad, rest, 512)
        self.api.vad_flush(self.vad)
        self.settle()
        if self.said:
            self.deliver()
        return " ".join(self.text)


def floats(data):
    values = array.array("h")
    values.frombytes(data[:len(data) // 2 * 2])
    return [value / 32768 for value in values]


# Microphone ------------------------------------------------------------------------------------------------------

class Format(c.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("tag", c.c_uint16), ("channels", c.c_uint16), ("rate", c.c_uint32), ("bytes", c.c_uint32), ("align", c.c_uint16), ("bits", c.c_uint16), ("extra", c.c_uint16)]


class Header(c.Structure):
    _fields_ = [("data", c.c_void_p), ("length", c.c_uint32), ("recorded", c.c_uint32), ("user", c.c_void_p), ("flags", c.c_uint32), ("loops", c.c_uint32),
                ("next", c.c_void_p), ("reserved", c.c_void_p)]


class Caps(c.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("maker", c.c_uint16), ("product", c.c_uint16), ("version", c.c_uint32), ("name", c.c_wchar * 32), ("formats", c.c_uint32), ("channels", c.c_uint16), ("reserved", c.c_uint16)]


def devices():
    winmm = c.WinDLL("winmm")
    found = []
    for index in range(winmm.waveInGetNumDevs()):
        caps = Caps()
        if winmm.waveInGetDevCapsW(c.c_size_t(index), c.byref(caps), c.sizeof(caps)) == 0:
            found.append(caps.name)
    return found


CAMERA = re.compile(r"camera|webcam|\bcam\b", re.I)
NO_VOICE = re.compile(r"cable|virtual|voicemeeter|stereo mix|what u hear|hdmi|digital", re.I)


def best(names, wanted, default):
    """The device to open. Windows often makes a webcam the default, and it hears the room more than the person. So a real microphone comes first."""
    if wanted in names:
        return wanted
    if default in names and not CAMERA.search(default):
        return default
    return next((name for name in names if not CAMERA.search(name) and not NO_VOICE.search(name)), default if default in names else names[0])


def preferred(winmm, names):
    number, flags = c.c_uint32(0xFFFFFFFF), c.c_uint32()
    winmm.waveInMessage(c.c_size_t(-1), 0x2015, c.byref(number), c.byref(flags))      # DRVM_MAPPER_PREFERRED_GET
    return names[number.value] if number.value < len(names) else ""


class Microphone:
    """Windows converts whatever the device records to 16 kHz mono."""

    def __init__(self, name=""):
        self.winmm = c.WinDLL("winmm")
        names = devices()
        if not names:
            raise RuntimeError("No microphone found. Connect one, or check Windows sound settings.")
        self.name = best(names, name, preferred(self.winmm, names))
        index = names.index(self.name)
        self.handle = c.c_void_p()
        form = Format(1, 1, RATE, RATE * 2, 2, 16, 0)
        code = self.winmm.waveInOpen(c.byref(self.handle), c.c_uint32(index), c.byref(form), c.c_void_p(0), c.c_void_p(0), 0)
        if code:
            self.handle = None
            raise RuntimeError("The microphone could not be opened. Allow desktop apps to use it in Windows Settings → Privacy → Microphone, "
                               "and close other apps that have taken it over.")
        self.blocks = []
        for _ in range(12):
            data = c.create_string_buffer(BLOCK * 2)
            header = Header(c.addressof(data), BLOCK * 2, 0, None, 0, 0, None, None)
            self.winmm.waveInPrepareHeader(self.handle, c.byref(header), c.sizeof(header))
            self.winmm.waveInAddBuffer(self.handle, c.byref(header), c.sizeof(header))
            self.blocks.append((data, header))
        self.at = 0
        self.winmm.waveInStart(self.handle)

    def read(self, wait=1.5):
        """The next 100 ms, or None when the device stopped delivering sound."""
        data, header = self.blocks[self.at]
        end = time.monotonic() + wait
        while not header.flags & 1:
            if time.monotonic() > end:
                return None
            time.sleep(.01)
        sound = data.raw[:header.recorded]
        header.flags &= ~1
        self.winmm.waveInAddBuffer(self.handle, c.byref(header), c.sizeof(header))
        self.at = (self.at + 1) % len(self.blocks)
        return sound

    def close(self):
        if self.handle:
            self.winmm.waveInReset(self.handle)
            for _, header in self.blocks:
                self.winmm.waveInUnprepareHeader(self.handle, c.byref(header), c.sizeof(header))
            self.winmm.waveInClose(self.handle)
            self.handle = None


# Commands --------------------------------------------------------------------------------------------------------

def record(recogniser, command, control):
    """Microphone to text until `stop` or `cancel`. Listening and recognising run side by side, so no sound is lost."""
    microphone = Microphone(command.get("device") or "")
    sound, stop = queue.Queue(), threading.Event()
    trouble = []

    def listen():
        while not stop.is_set():
            data = microphone.read()
            if data is None:
                trouble.append("The microphone stopped. What you said so far is kept.")
                break
            sound.put(data)
        sound.put(None)
    listener = threading.Thread(target=listen, daemon=True)
    phrases = Phrases(recogniser, command.get("vocabulary") or [], orders=command.get("orders") is True)
    emit("listening", device=microphone.name)
    listener.start()
    cancelled, started = False, time.monotonic()
    heard, warned = False, False
    limit = float(command.get("limit") or 600)
    try:
        while True:
            try:
                order = control.get_nowait()
            except queue.Empty:
                order = None
            if order in ("stop", "cancel") or time.monotonic() - started > limit:
                cancelled = order == "cancel"
                stop.set()
            if cancelled:
                break
            data = sound.get()
            while data is not None and sound.qsize():
                # Catch up after a slow phrase by taking everything that has arrived.
                more = sound.get()
                if more is None:
                    sound.put(None)
                    break
                data += more
            if data is None:
                break
            values = floats(data)
            emit("level", value=round(min(1.0, (sum(v * v for v in values[-BLOCK:]) / max(1, len(values[-BLOCK:]))) ** .5 * 6), 3))
            heard = heard or any(values)
            if not heard and not warned and time.monotonic() - started > 3:
                warned = True
                emit("silent", device=microphone.name)
            phrases.feed(values)
        if not cancelled:
            emit("finishing")
            text = phrases.finish()
            emit("final", text=text, changes=phrases.changes, note=trouble[0] if trouble else "")
        else:
            emit("cancelled")
    finally:
        stop.set()
        listener.join(3)
        microphone.close()
        phrases.close()


def recording(data):
    """16 kHz mono samples from a WAV file."""
    from io import BytesIO
    import wave
    with wave.open(BytesIO(data)) as file:
        channels, width, rate = file.getnchannels(), file.getsampwidth(), file.getframerate()
        if width != 2 or not 8000 <= rate <= 192000 or channels > 8 or file.getnframes() > rate * 3 * 3600:
            raise ValueError("Use a 16-bit PCM WAV file of up to three hours.")
        values = array.array("h")
        values.frombytes(file.readframes(file.getnframes()))
    mono = values if channels == 1 else array.array("h", (sum(values[i:i + channels]) // channels for i in range(0, len(values) - channels + 1, channels)))
    if rate == RATE:
        return [value / 32768 for value in mono]
    step = rate / RATE
    reach = max(1, round(step))
    out = []
    for n in range(int(len(mono) / step)):
        at = int(n * step)
        part = mono[at:at + reach]
        out.append(sum(part) / len(part) / 32768)
    return out


def transcribe(recogniser, command):
    phrases = Phrases(recogniser, command.get("vocabulary") or [], live=False)
    try:
        samples = recording(Path(command["path"]).read_bytes() if "path" in command else base64.b64decode(command["data"]))
        for start in range(0, len(samples), RATE * 5):
            phrases.feed(samples[start:start + RATE * 5])
        emit("final", text=phrases.finish(), changes=phrases.changes, note="")
    finally:
        phrases.close()


def main():
    runtime, model, vad, *rest = sys.argv[1:]
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    if os.name == "nt":
        # Below normal priority: dictation never slows the language model or the desktop.
        c.windll.kernel32.SetPriorityClass(c.c_void_p(-1), 0x4000)
    commands, control = queue.Queue(), queue.Queue()

    def reader():
        for line in sys.stdin:
            try:
                command = json.loads(line)
            except ValueError:
                continue
            (control if command.get("do") in ("stop", "cancel") else commands).put(command["do"] if command.get("do") in ("stop", "cancel") else command)
        os._exit(0)
    threading.Thread(target=reader, daemon=True).start()
    started = time.monotonic()
    try:
        recogniser = Recogniser(runtime, model, vad, int(rest[0]) if rest else 4)
    except (OSError, RuntimeError) as error:
        emit("error", text=str(error), fatal=True)
        return
    emit("ready", took=round(time.monotonic() - started, 2))
    while True:
        command = commands.get()
        while not control.empty():
            control.get()
        try:
            if command["do"] == "record":
                record(recogniser, command, control)
            elif command["do"] == "transcribe":
                transcribe(recogniser, command)
        except (RuntimeError, OSError, ValueError, EOFError) as error:
            emit("error", text=str(error) or "Speech recognition failed.", fatal=False)
        except Exception as error:  # A damaged file must not end the worker.
            emit("error", text=f"Speech recognition failed ({type(error).__name__}).", fatal=False)


if __name__ == "__main__":
    main()
