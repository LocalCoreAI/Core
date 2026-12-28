"""Matched local Responses benchmarks with exact wire requests and sampled telemetry."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import random
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import monotonic

import httpx

from backend.contracts import AppError, PromptMessage, ProviderConfig, Settings
from backend.harness import Harness
from backend.providers import PolyStrataProvider
from backend.store import Store, now
from benchmarks.run import normalize, read_json, run_case

ROOT = Path(__file__).parent
BASE_URL = ProviderConfig().base_url
ESSAY = {"id": "dog-essay", "category": "creative", "max_tokens": 2048,
         "turns": ["Write an essay on why dogs are the worst pet."],
         "rubric": "Clear thesis, developed arguments and a complete conclusion."}
CODE = {"id": "long-code", "category": "throughput", "max_tokens": 512,
        "turns": ["Write a standalone Python implementation of an LRU cache with TTL expiry, "
                  "an injected monotonic clock, validation, documentation, and eight separate "
                  "unittest cases. Return one code block without prose."]}
TEMPLATES = {
    "direct": {}, "standard": {}, "adaptive": {"optimization": "speed"},
    "defaults": {"provider_sampling_defaults": True, "seed": None},
    "direct-defaults": {"provider_sampling_defaults": True, "seed": None},
    "short-budget": {"max_tokens": 768},
    "direct-large-budget": {"max_tokens": 8109},
    "tool-auto": {"verification": "auto"},
    **{f"t{temp}": {"temperature": temp} for temp in (0.0, 0.3, 0.5, 0.7, 1.0)},
}
HARDWARE_FIELDS = (
    "gpu_util", "gpu_temp", "gpu_power", "gpu_mem_used", "gpu_mem_total",
    "gpu_mem_clock", "gpu_clock", "gpu_pcie_gen", "gpu_pcie_width", "gpu_pcie_rx_mb",
    "cpu", "ram_used", "ram_total", "disk_read_mb", "disk_write_mb",
)


class RecordingProvider(PolyStrataProvider):
    def __init__(self, client, config):
        super().__init__(client, config)
        self.requests = []

    async def _events(self, path, body):
        started = monotonic()
        record = {"path": path, "payload": body, "terminal": None, "first_generated_ms": None,
                  "first_answer_ms": None, "sent_utc": now()}
        self.requests.append(record)
        try:
            async for event in super()._events(path, body):
                kind = event.get("type")
                elapsed_ms = (monotonic() - started) * 1000
                if kind in ("response.reasoning_text.delta", "response.output_text.delta") and event.get("delta"):
                    if record["first_generated_ms"] is None:
                        record["first_generated_ms"] = elapsed_ms
                    if kind == "response.output_text.delta" and record["first_answer_ms"] is None:
                        record["first_answer_ms"] = elapsed_ms
                if kind in ("response.completed", "response.incomplete", "response.failed", "error"):
                    response = event.get("response") or {}
                    record["terminal"] = {"type": kind, "id": response.get("id"),
                                          "usage": response.get("usage"),
                                          "timings": event.get("timings"),
                                          "incomplete_details": response.get("incomplete_details")}
                yield event
        finally:
            record["stream_ms"] = (monotonic() - started) * 1000


async def fetch(client, url, path):
    response = await client.get(url + path)
    response.raise_for_status()
    return response.json()


async def monitor(client, origin, started, rows, stop, interval):
    while not stop.is_set():
        try:
            snapshot = await fetch(client, origin, "/metrics")
            data = snapshot.get("hardware") or {}
            live = snapshot.get("live") or {}
            rows.append({"at_ms": (monotonic() - started) * 1000, "sample_time": snapshot.get("time"),
                         "state": live.get("state"), "phase": live.get("phase"),
                         "generated": live.get("generated"), "queued": live.get("queued"),
                         **{key: data[key] for key in HARDWARE_FIELDS if data.get(key) is not None}})
        except (httpx.HTTPError, ValueError) as error:
            rows.append({"at_ms": (monotonic() - started) * 1000, "error": type(error).__name__})
        try:
            await asyncio.wait_for(stop.wait(), interval)
        except TimeoutError:
            pass


async def direct(provider, case, settings):
    messages = []
    attempts = []
    for text in case["turns"]:
        messages.append(PromptMessage(role="user", content=text))
        answer, reasoning, metrics, finish = [], [], {}, None
        async for event in provider.stream(messages, settings):
            if event.type == "answer":
                answer.append(event.text)
            if event.type == "reasoning":
                reasoning.append(event.text)
            if event.type == "metrics":
                metrics.update({key: value.model_dump() for key, value in event.metrics.items()})
            if event.type == "finished":
                finish = event.finish_reason
        content = "".join(answer)
        attempts.append({"answer": content, "reasoning": "".join(reasoning), "finish_reason": finish,
                         "metrics": metrics})
        if finish != "stop" or not content.strip():
            break
        messages.append(PromptMessage(role="assistant", content=content))
    last = attempts[-1]
    expected = case.get("expected")
    return {"attempts": attempts, "finish_reason": last["finish_reason"], "answer": last["answer"],
            "expected": expected, "rubric": case.get("rubric"),
            "correct": normalize(last["answer"]) == normalize(expected) if expected is not None else None,
            "natural_completion": len(attempts) == len(case["turns"]) and last["finish_reason"] == "stop"
            and bool(last["answer"].strip())}


async def trial(harness, store, provider, config, case, settings, profile, interval):
    started = monotonic()
    provider.requests.clear()
    before = await fetch(provider.client, provider.origin, "/metrics")
    seen = {record["id"] for record in before.get("requests", [])}
    samples = []
    stop = asyncio.Event()
    sampling = asyncio.create_task(monitor(provider.client, provider.origin, started, samples, stop, interval))
    try:
        if profile.startswith("direct"):
            result = await direct(provider, case, settings)
        else:
            result = await run_case(harness, store, provider, config, settings, case)
    except (AppError, TimeoutError, httpx.HTTPError) as error:
        result = {"finish_reason": "error", "error": str(error)}
    finally:
        stop.set()
        await sampling
    elapsed = (monotonic() - started) * 1000
    after = await fetch(provider.client, provider.origin, "/metrics")
    recent = [item for item in reversed(after.get("requests", [])) if item["id"] not in seen]
    # The monitor does not expose an API response ID common to both streams. Attribute only an
    # exact count of new records with matching terminal token counters and no observed queue.
    ordered = len(recent) == len(provider.requests) and not any(sample.get("queued") for sample in samples)
    for record, entry in zip(provider.requests, recent):
        usage = (record["terminal"] or {}).get("usage") or {}
        ordered = ordered and (entry["prompt_tokens"], entry["output_tokens"]) == (
            usage.get("input_tokens"), usage.get("output_tokens"))
    return {**result, "wall_ms": elapsed, "wire_requests": list(provider.requests),
            "monitor_requests": recent if ordered else [], "unassigned_monitor_records": len(recent) if not ordered else 0,
            "monitor_samples": samples, "engine_before": before.get("engine"), "engine_after": after.get("engine")}


def cases():
    regression = read_json(ROOT / "barnum-v1.json") + read_json(ROOT / "reliability-v1.json")
    context = "\n".join(f"Entry {i}: orders arrive in batches and each batch has a different owner."
                        for i in range(240))
    synthetic = [
        {"id": "short-json", "category": "structured", "max_tokens": 96, "expected": '{"ready":true,"count":3}',
         "turns": ['Return exactly this JSON with no Markdown: {"ready":true,"count":3}']},
        {"id": "repetitive", "category": "throughput", "max_tokens": 512,
         "turns": ["Keep listing consecutive integers starting from zero, separated by a newline. Continue through 1000."]},
        {"id": "long-short", "category": "context", "max_tokens": 128, "expected": "Cobalt",
         "turns": ["The first container was marked Cobalt.\n" + context +
                   "\nWhat was the first container marked? Return only the word."]},
        {"id": "long-long", "category": "context", "max_tokens": 640,
         "turns": [context + "\nExplain how to implement a fair batching scheduler. Give ten detailed examples."]},
        {"id": "low-predictability", "category": "throughput", "max_tokens": 512,
         "turns": ["Write 30 distinct surprising lines of dialogue for a surreal courtroom comedy. "
                   "Each line should be at least 15 words and introduce new concrete details."]},
    ]
    return {item["id"]: item for item in [ESSAY, CODE, *synthetic, *regression]}


async def run(args, selected):
    config = ProviderConfig(base_url=args.url)
    async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(180, connect=4)) as client:
        with TemporaryDirectory() as scratch, args.output.open("x", encoding="utf-8") as journal:
            provider = RecordingProvider(client, config)
            props = await fetch(client, provider.origin, "/props")
            models = await provider.list_models()
            model = next((model for model in models if model.id == (args.model or props.get("model_alias"))), None)
            if model is None:
                raise ValueError("Select an advertised model with --model.")
            store = Store(Path(scratch) / "audit.sqlite3")
            store.initialize(config)
            harness = Harness(store, timeout=240)
            monitor_start = await fetch(client, provider.origin, "/metrics")
            if (monitor_start.get("live") or {}).get("queued") or \
                    (monitor_start.get("live") or {}).get("state") in ("reading", "generating"):
                raise ValueError("Inference is busy. Start the benchmark when the model is idle.")
            template = props.get("chat_template")
            metadata = {"url": config.base_url, "model": model.model_dump(), "engine_build": props.get("build_info"),
                        "model_file": Path(props.get("model_path", "")).name,
                        "engine_defaults": props.get("default_generation_settings"),
                        "chat_template_sha256": sha256(template.encode()).hexdigest() if isinstance(template, str) else None,
                        "order_seed": args.order_seed, "label": args.label, "sample_interval_s": args.interval,
                        "hardware_static": {key: value for key, value in (monitor_start.get("hardware_static") or {}).items()
                                            if key != "server_ip"},
                        "engine_configuration": read_json(args.engine_metadata) if args.engine_metadata else None}
            def emit(row):
                journal.write(json.dumps({"timestamp_utc": now(), **row}, ensure_ascii=False) + "\n")
                journal.flush()

            emit({"type": "metadata", **metadata})
            warmup = {"id": "warmup", "turns": ["Say READY."], "max_tokens": 16}
            if not args.no_warmup:
                state = Settings(model=model.id, max_tokens=16, reasoning="instant", seed=args.seed)
                emit({"type": "warmup", **await trial(harness, store, provider, config, warmup, state, "direct",
                                                     args.interval)})
            rng = random.Random(args.order_seed)
            for repeat in range(1, args.repeats + 1):
                group = selected.copy()
                rng.shuffle(group)
                for case in group:
                    profiles = args.profiles.copy()
                    rng.shuffle(profiles)
                    for profile in profiles:
                        values = {"model": model.id, "max_tokens": case["max_tokens"], "reasoning": args.reasoning,
                                  "seed": args.seed, **TEMPLATES[profile]}
                        if args.token_cap:
                            values["max_tokens"] = min(values["max_tokens"], args.token_cap)
                        settings = Settings(**values)
                        result = await trial(harness, store, provider, config, case, settings, profile, args.interval)
                        emit({"type": "trial", "case": case["id"], "profile": profile, "repeat": repeat,
                              "prompts": case["turns"], "settings": settings.model_dump(), **result})
                        runs = result["wire_requests"]
                        timing = ((runs[-1]["terminal"] or {}).get("timings") or {}) if runs else {}
                        print(f"{case['id']:15} {profile:16} r{repeat} "
                              f"{timing.get('predicted_per_second')} t/s ({result['finish_reason']})", flush=True)
                        if result.get("error") or result["finish_reason"] in ("error", "preflight_error", None):
                            raise RuntimeError("Trial failed. See the journal for the recorded error.")
                        if any(sample.get("queued") for sample in result["monitor_samples"]):
                            raise RuntimeError("Concurrent traffic observed. The contaminated trial was recorded.")


def summarize(path):
    groups = {}
    for row in read_jsonl(path):
        if row["type"] != "trial":
            continue
        key = f"{row['case']}/{row['profile']}"
        group = groups.setdefault(key, {"tps": [], "tokens": [], "wall_ms": [], "first_ms": [],
                                        "answer_ms": [], "prefill_tps": [], "acceptance": [], "stops": [],
                                        "graded_correct": []})
        group["wall_ms"].append(row["wall_ms"])
        group["stops"].append(row["finish_reason"])
        if row.get("correct") is not None:
            group["graded_correct"].append(row["correct"])
        for request in row["wire_requests"]:
            terminal = request["terminal"] or {}
            timings = terminal.get("timings") or {}
            usage = terminal.get("usage") or {}
            offered = timings.get("draft_n")
            for name, value in (("tps", timings.get("predicted_per_second")), ("tokens", usage.get("output_tokens")),
                                ("first_ms", request["first_generated_ms"]), ("answer_ms", request["first_answer_ms"]),
                                ("prefill_tps", timings.get("prompt_per_second")),
                                ("acceptance", timings["draft_n_accepted"] / offered
                                 if offered and timings.get("draft_n_accepted") is not None else None)):
                if value is not None:
                    group[name].append(value)
    return {key: {**values, "median_tps": median(values["tps"]) if values["tps"] else None,
                  "mean_tps": mean(values["tps"]) if values["tps"] else None} for key, values in groups.items()}


def read_jsonl(path):
    with path.open(encoding="utf-8-sig") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=BASE_URL)
    parser.add_argument("--model")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--engine-metadata", type=Path, help="JSON snapshot of launch arguments and build for this arm")
    parser.add_argument("--label", default="installed")
    parser.add_argument("--case", action="append", choices=cases(), dest="case_ids")
    parser.add_argument("--profile", action="append", choices=TEMPLATES, dest="profiles")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--order-seed", type=int, default=124)
    parser.add_argument("--reasoning", choices=("default", "instant", "low", "high", "xhigh"), default="instant")
    parser.add_argument("--token-cap", type=int)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--no-warmup", action="store_true")
    args = parser.parse_args()
    if args.summary:
        print(json.dumps(summarize(args.summary), indent=2))
        return
    if not args.output or not 1 <= args.repeats <= 20 or not .5 <= args.interval <= 30:
        parser.error("Specify a new --output, 1–20 repeats, and a sampling interval of 0.5–30 seconds.")
    if args.token_cap is not None and not 1 <= args.token_cap <= 32768:
        parser.error("--token-cap must be between 1 and 32768.")
    args.profiles = args.profiles or ["direct", "standard", "adaptive"]
    catalog = cases()
    selected = [catalog[key] for key in (args.case_ids or ["dog-essay", "long-code"])]
    asyncio.run(run(args, selected))


if __name__ == "__main__":
    main()

