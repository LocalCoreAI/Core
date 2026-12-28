"""Run paired local inference experiments and export the recorded generations."""
import argparse
import asyncio
import csv
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import re
from statistics import mean, median, quantiles
from tempfile import TemporaryDirectory
from time import monotonic

import httpx

from backend.contracts import AppError, Generate, ProviderConfig, Settings
from backend.harness import Harness
from backend.providers import make_provider
from backend.store import Store, now


def normalize(value: str) -> str:
    return value.strip()


def parse_answer(text):
    from backend.tool_registry import unique_fields, reject_constant
    return json.loads(text, object_pairs_hook=unique_fields, parse_constant=reject_constant)


def grade(answer, case):
    if "expected" in case:
        return normalize(answer) == normalize(case["expected"]) if answer.strip() else False
    if "expected_json" not in case and "schedule" not in case:
        return None
    try:
        value = parse_answer(answer)
    except (ValueError, RecursionError):
        return False
    if "expected_json" in case:
        # Canonical serialization also distinguishes JSON booleans from numbers.
        return json.dumps(value, sort_keys=True) == json.dumps(case["expected_json"], sort_keys=True)
    return valid_schedule(value, case["schedule"])


def valid_schedule(value, spec):
    if not isinstance(value, dict) or type(value.get("makespan")) is not int or value["makespan"] != spec["optimum"]:
        return False
    if set(value) - {"makespan", "start", "machine", "proof"}:
        return False
    if "proof" in value and not isinstance(value["proof"], str):
        return False
    starts = value.get("start")
    machines = value.get("machine")
    tasks = spec["duration"]
    if not isinstance(starts, dict) or not isinstance(machines, dict) or set(starts) != set(tasks) or set(machines) != set(tasks):
        return False
    if any(type(starts[task]) is not int or starts[task] < 0 or type(machines[task]) is not int or
           not 1 <= machines[task] <= spec["machines"] for task in tasks):
        return False
    finish = {task: starts[task] + duration for task, duration in tasks.items()}
    if max(finish.values()) != value["makespan"] or any(finish[a] > starts[b] for a, b in spec["before"]):
        return False
    for machine in range(1, spec["machines"] + 1):
        ordered = sorted((task for task in tasks if machines[task] == machine), key=starts.__getitem__)
        if any(finish[a] > starts[b] for a, b in zip(ordered, ordered[1:])):
            return False
    return True


def schedule_content(answer, spec):
    # Score feasibility independently when a model wraps an otherwise valid object in a fence.
    wrapped = re.fullmatch(r"```(?:json)?\s*\n([\s\S]*?)\n```", answer.strip(), re.IGNORECASE)
    try:
        value = parse_answer(wrapped.group(1) if wrapped else answer)
    except (ValueError, RecursionError):
        return False
    return valid_schedule(value, spec)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def select_cases(suite, ids, split):
    for case in suite:
        turns = case.get("turns")
        if (not isinstance(turns, list) or not turns or
                any(not isinstance(t, str) or not t.strip() or len(t) > 100000 for t in turns)):
            raise ValueError("Each case needs a list of nonempty prompts.")
        if case.get("split","development") not in ("development","holdout"):
            raise ValueError("Unknown case split.")
        if sum(k in case for k in ("expected","expected_json","schedule","grade_tests")) > 1:
            raise ValueError("Choose one grading method per case.")
        if (not all(isinstance(case.get(k),str) and case[k].strip() for k in ("id","category"))
                or type(case.get("max_tokens")) is not int or not 1 <= case["max_tokens"] <= 32768):
            raise ValueError("Each case needs an ID, a category and a valid output limit.")
    if len({case["id"] for case in suite}) != len(suite):
        raise ValueError("Duplicate case IDs in the suite.")
    selected = [case for case in suite if (not ids or case["id"] in ids)
                and (split == "all" or case.get("split", "development") == split)]
    if not selected or set(ids) - {case["id"] for case in selected}:
        raise ValueError("Select valid case IDs within the chosen split.")
    return selected


async def connected() -> bool:
    return False


async def provenance(provider, config):
    models = await provider.list_models()
    metadata = {"models": [model.model_dump() for model in models], "runner_host": {
        "system": platform.system(), "release": platform.release(), "machine": platform.machine(),
        "cpu_identifier": os.environ.get("PROCESSOR_IDENTIFIER"),
    }}
    if config.kind == "polystrata":
        for route, key in (("/props", "props"), ("/metrics", "monitor")):
            try:
                data = await provider._json("GET", provider.origin + route)
            except AppError:
                continue
            if key == "props":
                metadata.update({"build": data.get("build_info"),
                                 "engine_defaults": data.get("default_generation_settings")})
                model_file = str(data.get("model_path") or "").replace(chr(92), "/").split("/")[-1]
                metadata["model_file"] = model_file or None
                metadata["model_revision"] = None
                if model_file.startswith("Qwen4-35B-A3B-UD-"):
                    metadata["quantization"] = model_file.split("-00001-", 1)[0].removeprefix("Qwen4-35B-A3B-")
            else:
                engine, static, hardware = [data.get(key) or {} for key in ("engine", "hardware_static", "hardware")]
                metadata["engine"] = {key: engine.get(key) for key in
                                      ("version", "context", "sessions", "conversation_cache_mib", "drafting")}
                metadata["hardware"] = {
                    **{key: static.get(key) for key in ("gpu_name", "cpu_name", "cores", "threads")},
                    **{key: hardware.get(key) for key in ("gpu_mem_total", "ram_total", "mem_total")},
                }
                metadata["kv_cache"] = "server managed; see per-turn cached token counts"
    return metadata


def count_total(attempts, metric):
    values = [item["metrics"].get(metric) for item in attempts if item.get("dispatched", True)
              and item["metrics"].get("inference_rounds", {}).get("value") != 0]
    if any(value is None for value in values):
        return None
    return sum(value["value"] for value in values)


async def grade_execution(answer, case):
    from backend.python_tool import python_checks
    from backend.tool_registry import ToolFailure

    from backend.python_tool import python_blocks
    code = python_blocks(answer)
    if len(code) != 1:
        return False, "Expected one Python code block."
    try:
        return await python_checks(code[0], case["grade_tests"], {})
    except ToolFailure as error:
        return None, str(error)


async def run_case(harness, store, provider, config, target, case):
    conversation = store.create()
    attempts = []
    started = monotonic()
    for prompt in case["turns"]:
        try:
            job = await harness.start(conversation.id, Generate(
                content=prompt, settings=target,
                verification_tests=case.get("verification_tests") if target.auto_verify else None,
            ),
                                      provider, config, connected)
        except AppError as error:
            attempts.append({"dispatched": False, "user_prompt": prompt, "prompt": None, "finish_reason": "preflight_error",
                             "error": str(error), "metrics": {}, "answer": "", "reasoning": ""})
            break
        await job.task
        message = job.assistant
        attempts.append({
            "dispatched": message.metrics.get("inference_rounds") is None or message.metrics["inference_rounds"].value > 0, "user_prompt": prompt, "prompt": [item.model_dump() for item in job.prepared.messages],
            "context": job.prepared.context.model_dump(), "settings": job.prepared.settings.model_dump(),
            "status": message.status, "finish_reason": message.finish_reason, "error": message.error,
            "metrics": {key: metric.model_dump() for key, metric in message.metrics.items()},
            "tool_runs": [record.model_dump() for record in message.tool_runs],
            "inference_rounds": [record.model_dump() for record in message.inference_rounds],
            "answer": message.content, "reasoning": message.reasoning,
            "verification_report": message.verification_report.model_dump() if message.verification_report else None,
        })
        if message.status != "complete" or message.finish_reason != "stop" or not message.content.strip():
            break
    last = attempts[-1]
    answer = last["answer"]
    finish = last["finish_reason"]
    natural = (len(attempts) == len(case["turns"]) and last.get("status") == "complete"
               and finish == "stop" and bool(answer.strip()))
    expected = case.get("expected")
    input_tokens = count_total(attempts, "input_tokens")
    output_tokens = count_total(attempts, "output_tokens")
    wall_ms = round((monotonic() - started) * 1000, 2)
    correct, grade_detail = (await grade_execution(answer, case) if "grade_tests" in case
                             else (grade(answer, case), None))
    return {
        "natural_completion": natural, "finish_reason": finish,
        "truncation_phase": ("answer" if answer.strip() else "reasoning" if last["reasoning"] else "unknown")
        if finish == "length" else None,
        "correct": correct, "grade_detail": grade_detail,
        **({"schedule_valid": schedule_content(answer, case["schedule"])} if "schedule" in case else {}),
        "answer": answer, "expected": expected, "grading_revision": 2, "rubric": case.get("rubric"),
        "wall_ms": wall_ms,
        "tool_failures": sum(not record["ok"] for attempt in attempts for record in attempt.get("tool_runs", [])),
        "tool_calls": sum(len(attempt.get("tool_runs", [])) for attempt in attempts),
        "verification_outcome": (last.get("verification_report") or {}).get("status"),
        "total_generated_tokens": output_tokens,
        "total_input_plus_output_tokens": input_tokens + output_tokens
        if input_tokens is not None and output_tokens is not None else None,
        "inference_requests": sum(int(attempt["metrics"].get("inference_rounds", {"value": 1})["value"])
                                  for attempt in attempts if attempt["dispatched"]),
        "tool_overhead_ms": round(sum(run["duration_ms"] for attempt in attempts
                                      for run in attempt.get("tool_runs", [])), 3),
        "attempts": attempts,
    }


async def run(cases, profiles, config, repeats, order_seed, server_metadata, write_row):
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(180, connect=4)) as client:
        key = os.environ.get("WORKBENCH_PROVIDER_API_KEY", "")
        configured_url = os.environ.get("WORKBENCH_PROVIDER_URL", ProviderConfig().base_url)
        provider = make_provider(client, config, key if configured_url.rstrip("/") == config.base_url else "")
        metadata = await provenance(provider, config)
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / "bench.sqlite3")
            store.initialize(config)
            harness = Harness(store, timeout=180)
            rng = random.Random(order_seed)
            for repeat in range(1, repeats + 1):
                round_cases = list(cases)
                rng.shuffle(round_cases)
                for case in round_cases:
                    paired_order = list(profiles.items())
                    rng.shuffle(paired_order)
                    for profile, settings in paired_order:
                        data = settings.model_dump()
                        data["max_tokens"] = min(settings.max_tokens, case["max_tokens"])
                        if data["reasoning_budget_tokens"] is not None:
                            cap = data["max_tokens"] - 1
                            data["reasoning_budget_tokens"] = min(data["reasoning_budget_tokens"], cap) if cap else None
                        target = Settings.model_validate(data)
                        result = await run_case(harness, store, provider, config, target, case)
                        row = {
                            "case": case["id"], "category": case["category"], "split": case.get("split"),
                            "difficulty": case.get("difficulty"), "profile": profile, "repeat": repeat,
                            "timestamp_utc": now(), "order_seed": order_seed, "provider": config.model_dump(),
                            "environment": metadata, "experiment_metadata": server_metadata,
                            "requested_settings": target.model_dump(), **result,
                        }
                        write_row(row)
                        print(f"{case['id']:20} {profile:16} {str(row['finish_reason']):10} "
                              f"{row['total_generated_tokens']} tokens, correct={row['correct']}", flush=True)


def summarize(rows, grades=None):
    grades = grades or {}
    grouped = {}
    seen = set()
    for row in rows:
        key = f"{row['profile']}/{row['case']}/{row['repeat']}"
        if key in seen:
            raise ValueError(f"Duplicate trial {key}")
        seen.add(key)
        if key in grades and (type(grades[key]) is not bool or row["correct"] is not None):
            raise ValueError("Only open cases can receive boolean manual grades.")
        grouped.setdefault(row["profile"], []).append(row)
    output = {}
    for profile, group in grouped.items():
        durations = [row["wall_ms"] for row in group]
        judgment = [
            grades.get(f"{profile}/{row['case']}/{row['repeat']}", row["correct"]) for row in group
        ]
        graded = sum(value is not None for value in judgment)
        successful = sum(row["natural_completion"] and value is True for row, value in zip(group, judgment))
        unresolved = sum(row["natural_completion"] and value is None for row, value in zip(group, judgment))
        counts = [row["total_generated_tokens"] for row in group]
        tokens = None if any(count is None for count in counts) else sum(counts)
        combined_counts = [row.get("total_input_plus_output_tokens") for row in group]
        metrics = {
            key: [attempt["metrics"][key]["value"] for row in group for attempt in row["attempts"]
                  if key in attempt["metrics"]]
            for key in ("input_tokens", "cached_tokens", "reasoning_tokens", "answer_tokens",
                        "first_answer_ms", "first_meaningful_ms", "first_tool_request_ms", "first_tool_result_ms",
                        "decode_tokens_per_second", "inference_ms", "tool_ms", "verification_ms", "total_ms")
        }
        answer_count = sum(len(row["attempts"]) for row in group)
        ratio = (sum(metrics["reasoning_tokens"]) / sum(metrics["answer_tokens"])
                 if len(metrics["answer_tokens"]) == len(metrics["reasoning_tokens"]) == answer_count
                 and sum(metrics["answer_tokens"]) else None)
        tool_runs = [run for row in group for attempt in row["attempts"] for run in attempt.get("tool_runs", [])]
        outcomes = Counter(row["verification_outcome"] for row in group if row.get("verification_outcome"))
        inference_times = metrics["inference_ms"]

        def total(metric):
            values = metrics[metric]
            return sum(values) if values and len(values) == answer_count else None
        output[profile] = {
            "tool_calls": len(tool_runs),
            "tool_failures": sum(not run["ok"] for run in tool_runs),
            "verification_outcomes": dict(outcomes),
            "tool_ms": total("tool_ms"),
            "verification_ms": total("verification_ms"),
            "cases": len(group), "graded": graded, "successful": successful,
            "accuracy_on_graded": sum(value is True for value in judgment) / graded if graded else None,
            "completion_rate": mean(row["natural_completion"] for row in group),
            "truncation_rate": mean(row["truncation_phase"] is not None for row in group),
            "generated_tokens": tokens,
            "input_plus_output_tokens": None if any(count is None for count in combined_counts) else sum(combined_counts),
            "mean_generated_tokens_per_case": tokens / len(group) if tokens is not None else None,
            "tokens_per_success": tokens / successful if tokens is not None and successful and not unresolved else None,
            "mean_wall_ms": mean(durations), "median_wall_ms": median(durations),
            "p95_wall_ms": quantiles(durations, n=20, method="inclusive")[-1] if len(durations) > 1 else durations[0],
            "wall_ms_per_success": sum(durations) / successful if successful and not unresolved else None,
            "inference_ms_per_success": sum(inference_times) / successful
            if successful and not unresolved and inference_times and len(inference_times) == answer_count else None,
            "median_first_answer_ms": median(metrics["first_answer_ms"]) if metrics["first_answer_ms"] else None,
            "median_first_meaningful_ms": median(metrics["first_meaningful_ms"]) if metrics["first_meaningful_ms"] else None,
            "median_first_tool_request_ms": median(metrics["first_tool_request_ms"])
            if metrics["first_tool_request_ms"] else None,
            "median_first_tool_result_ms": median(metrics["first_tool_result_ms"])
            if metrics["first_tool_result_ms"] else None,
            "median_decode_tokens_per_second": median(metrics["decode_tokens_per_second"])
            if metrics["decode_tokens_per_second"] else None,
            "median_input_tokens": median(metrics["input_tokens"]) if metrics["input_tokens"] else None,
            "cached_tokens_observed": sum(metrics["cached_tokens"]) if metrics["cached_tokens"] else None,
            "reasoning_to_answer_token_ratio": ratio,
        }
    return output


def pareto_frontier(stats):
    candidates = {name: (1 - row["accuracy_on_graded"], 1 - row["completion_rate"],
                         row["tokens_per_success"], row["wall_ms_per_success"]) for name, row in stats.items()
                  if row["graded"] == row["cases"] and row["tokens_per_success"] is not None}
    return [name for name, point in candidates.items()
            if not any(other != point and all(a <= b for a, b in zip(other, point))
                       for other in candidates.values())]


def read_results(path):
    if path.suffix.lower() == ".jsonl":
        with path.open(encoding="utf-8-sig") as journal:
            return [json.loads(line) for line in journal if line.strip()]
    return read_json(path)


def export(rows, path):
    with path.open("x", newline="", encoding="utf-8") as file:
        if path.suffix.lower() == ".csv":
            writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
            writer.writeheader()
            writer.writerows({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
                              for key, value in row.items()} for row in rows)
        else:
            json.dump(rows, file, ensure_ascii=False, indent=2)
            file.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--case-cap", action="append", default=[], metavar="CASE=TOKENS",
                        help="Replace the suite's output limit for a selected case in every profile.")
    parser.add_argument("--suite", type=Path, default=Path(__file__).with_name("barnum-v1.json"))
    parser.add_argument("--split", choices=("development", "holdout", "all"), default="development")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--order-seed", type=int, default=61)
    parser.add_argument("--profiles", type=Path, help="JSON object mapping profile names to settings overrides.")
    parser.add_argument("--profile", action="append", default=[], help="Select profiles from the profiles JSON.")
    parser.add_argument("--policy", choices=("both", "default", "efficient"), help="Compare the legacy prompt policies.")
    parser.add_argument("--settings-file", type=Path, help="Common generation settings JSON.")
    parser.add_argument("--endpoint", default=os.environ.get("WORKBENCH_PROVIDER_URL", ProviderConfig().base_url))
    parser.add_argument("--adapter", choices=("polystrata", "openai"), default="polystrata")
    parser.add_argument("--out", type=Path, help="New JSONL journal or JSON/CSV export.")
    parser.add_argument("--summarize", type=Path, help="Read an existing JSONL or JSON run without inference.")
    parser.add_argument("--grades", type=Path, help="Manual grades keyed by profile/case/repeat, with boolean values.")
    args = parser.parse_args()
    if args.out and (args.out.suffix.lower() not in (".jsonl", ".json", ".csv") or args.out.exists()):
        parser.error("--out must be a new .jsonl, .json or .csv file")
    if args.summarize:
        rows = read_results(args.summarize)
        if not rows:
            parser.error("There are no benchmark rows to summarize.")
        grades = read_json(args.grades) if args.grades else {}
        entities = {f"{row['profile']}/{row['case']}/{row['repeat']}": row for row in rows}
        if any(type(value) is not bool or key not in entities or entities[key]["correct"] is not None
               for key, value in grades.items()):
            parser.error("Manual grades must be booleans keyed to open-ended rows.")
        if args.out:
            if args.out.suffix.lower() == ".jsonl":
                parser.error("Use .json or .csv for a summary input export.")
            export([row | {"manual_grade": grades.get(f"{row['profile']}/{row['case']}/{row['repeat']}")}
                    for row in rows], args.out)
        overall = summarize(rows, grades)
        pairs = {(row["case"], row["repeat"]) for row in rows}
        paired = all({(row["case"], row["repeat"]) for row in rows if row["profile"] == name} == pairs
                     for name in overall)
        summary = {"overall": overall, "pareto_profiles": pareto_frontier(overall) if paired else [],
                   "categories": {
            category: summarize([row for row in rows if row["category"] == category], grades)
            for category in sorted({row["category"] for row in rows})}}
        print(json.dumps(summary, indent=2))
        return
    if not args.out or not 1 <= args.repeats <= 10 or (args.profiles and args.policy):
        parser.error("Provide --out, 1–10 repeats and at most one of --profiles and --policy.")
    base = read_json(args.settings_file) if args.settings_file else {}
    patches = read_json(args.profiles) if args.profiles else {"engine-default": {"provider_sampling_defaults": True}}
    if args.policy:
        policies = ("default", "efficient") if args.policy == "both" else (args.policy,)
        patches = {policy: {"prompt_policy": policy} for policy in policies}
    if set(args.profile) - set(patches) or not patches:
        parser.error("Select available profiles.")
    profiles = {name: Settings.model_validate(base | patch) for name, patch in patches.items()
                if not args.profile or name in args.profile}
    cases = select_cases(read_json(args.suite), args.case, args.split)
    overrides = {}
    for override in args.case_cap:
        case_id, _, value = override.partition("=")
        if case_id not in {case["id"] for case in cases} or not value.isascii() or not value.isdecimal():
            parser.error("--case-cap requires a selected case ID and an integer token limit")
        if case_id in overrides or not 1 <= int(value) <= 32768:
            parser.error("--case-cap accepts one override per case, between 1 and 32768 tokens")
        overrides[case_id] = int(value)
    cases = [case | {"max_tokens": overrides.get(case["id"], case["max_tokens"])} for case in cases]
    config = ProviderConfig(kind=args.adapter, base_url=args.endpoint)
    metadata = {"suite": args.suite.name, "suite_sha256": sha256(args.suite.read_bytes()).hexdigest(),
                "case_caps": overrides}
    journal = args.out if args.out.suffix.lower() == ".jsonl" else args.out.with_suffix(args.out.suffix + ".jsonl")
    with journal.open("x", newline="", encoding="utf-8") as file:
        def checkpoint(row):
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
            file.flush()

        asyncio.run(run(cases, profiles, config, args.repeats, args.order_seed, metadata, checkpoint))
    if journal != args.out:
        export(read_results(journal), args.out)
    print(f"Saved benchmark rows to {args.out}")


if __name__ == "__main__":
    main()
