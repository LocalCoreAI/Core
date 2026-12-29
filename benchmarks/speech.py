"""Compares speech models on this PC: word errors, technical terms, speed and memory. Real recogniser, no mocks.

speech.py --runtime DIR --vad FILE --model NAME=DIR [--model ...] --set NAME=DIR [--set ...] --out FILE
Each set folder holds 16 kHz WAV files and refs.txt with `file|reference text` lines."""
import argparse
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
SAME = {"mister": "mr", "missus": "mrs", "doctor": "dr", "okay": "ok", "colour": "color", "honour": "honor", "favour": "favor", "grey": "gray", "labour": "labor",
        "neighbour": "neighbor", "towards": "toward", "saint": "st"}


def number(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return ONES[n // 100] + " hundred" + (" " + number(n % 100) if n % 100 else "")
    return number(n // 1000) + " thousand" + (" " + number(n % 1000) if n % 1000 else "") if n < 1_000_000 else str(n)


def words(text):
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text.lower()).replace("’", "'")
    text = re.sub(r"\d+", lambda m: f" {number(int(m[0]))} ", text)
    out = re.findall(r"[a-z]+(?:'[a-z]+)?", text)
    return [SAME.get(word, word) for word in out if word != "and"]


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


class Worker:
    def __init__(self, runtime, model, vad, threads):
        self.child = subprocess.Popen([sys._base_executable, "-I", "-B", str(ROOT / "backend/speech_worker.py"), runtime, model, vad, str(threads)],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
        self.ready = json.loads(self.child.stdout.readline())
        assert self.ready["event"] == "ready", self.ready

    def run(self, path, vocabulary):
        started = time.perf_counter()
        self.child.stdin.write(json.dumps(dict(do="transcribe", path=str(path), vocabulary=vocabulary)) + "\n")
        self.child.stdin.flush()
        took = []
        while True:
            event = json.loads(self.child.stdout.readline())
            if event["event"] == "phrase":
                took.append(event["took"])
            if event["event"] in ("final", "error"):
                return event.get("text", ""), time.perf_counter() - started, took, event.get("changes", [])


def main():
    from backend.resources import used
    from backend.speech import TERMS
    parser = argparse.ArgumentParser()
    for name in ("runtime", "vad", "out"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--model", action="append", required=True)
    parser.add_argument("--set", action="append", required=True)
    parser.add_argument("--threads", type=int, default=6)
    options = parser.parse_args()
    results = {}
    for item in options.model:
        name, _, folder = item.partition("=")
        worker = Worker(options.runtime, folder, options.vad, options.threads)
        row = results[name] = dict(load_seconds=worker.ready["took"], disk_mb=round(sum(f.stat().st_size for f in Path(folder).iterdir() if f.is_file()) / 1e6))
        for item in options.set:
            label, _, place = item.partition("=")
            for biased in ((False, True) if label == "technical" else (False,)):
                errors = total = seconds = sound = hits = terms = 0
                phrase, misses = [], []
                for line in (Path(place) / "refs.txt").read_text(encoding="utf-8").splitlines():
                    file, _, wanted = line.partition("|")
                    path = Path(place) / f"{file}.wav"
                    heard, spent, took, _ = worker.run(path, list(TERMS) if biased else [])
                    errors += distance(words(wanted), words(heard))
                    total += len(words(wanted))
                    seconds += spent
                    phrase += took
                    sound += (path.stat().st_size - 44) / 32000
                    for term in re.findall(r"\b(?:PolyStrata|Qwen|ROCm|HIP|GGUF|IQ4_XS|MTP|VRAM|llama\.cpp|GitHub|WebSocket|SQLite|ValueError|pytest|JSON|Vulkan|Rust|Python)\b", wanted):
                        terms += 1
                        hits += term in heard
                    if label == "technical":
                        misses.append([wanted, heard])
                row[label + (" + vocabulary" if biased else "")] = dict(
                    word_error_percent=round(100 * errors / total, 2), words=total, real_time_factor=round(seconds / sound, 4),
                    phrase_seconds_median=round(statistics.median(phrase), 3), phrase_seconds_max=round(max(phrase), 3),
                    **(dict(terms=f"{hits}/{terms}", texts=misses) if terms else {}))
        row["memory_mb"] = round(used(worker.child.pid) / 1e6)
        worker.child.kill()
        print(name, json.dumps({k: {a: b for a, b in v.items() if a != "texts"} if isinstance(v, dict) else v for k, v in row.items()}), flush=True)
    Path(options.out).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
