"""Run an isolated PolyStrata launch-argument sweep against the existing model files."""
import argparse
import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import socket
import subprocess
import sys
from time import monotonic

import httpx

from backend.contracts import ProviderConfig
from benchmarks.performance_audit import cases

ARMS = {
    "stock": (),
    "no-draft": ("--window", "1", "--lookup", "0", "--no-draft"),
    "draft-q4": ("--draft-head-q4",),
    "ple-direct": ("--ple-direct",),
    "threads-8": ("--threads", "8"),
    "threads-22": ("--threads", "22"),
    "basinkv": ("--basinkv",),
    "context-4096": ("--max-context", "4096"),
}
ACTIVE = {"reading", "generating"}


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def launch_args(original, arm):
    # The installed base config appears first. Remove changed single-value parameters explicitly.
    overrides = [item for item in arm if item in ("--threads", "--max-context", "--window", "--lookup")]
    result = list(original)
    for option in overrides:
        if option in result:
            index = result.index(option)
            del result[index:index + 2]
    return result + list(arm)


async def endpoint(client, origin, path, *, post=False):
    response = await (client.post(origin + path, json={}) if post else client.get(origin + path))
    response.raise_for_status()
    return response.json()


async def ready(client, origin, process):
    deadline = monotonic() + 180
    while monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Scratch PolyStrata stopped with exit code {process.returncode}.")
        try:
            return await endpoint(client, origin, "/health")
        except httpx.TransportError:
            await asyncio.sleep(1)
    raise TimeoutError("Scratch PolyStrata did not open its API within 180 seconds.")


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    process.wait(timeout=15)


async def run_arm(args, client, primary, original, original_profile, python, server, arm, build):
    if Path(args.run_dir / arm).exists():
        raise FileExistsError(f"{arm} already exists in the output directory.")
    folder = (args.run_dir / arm).resolve()
    folder.mkdir()
    profile = folder / "expert-profile.txt"
    shutil.copyfile(original_profile, profile)
    effective = copy.deepcopy(original)
    effective.update(port=args.port, host="127.0.0.1", open_browser=False, log=str(folder / "engine.log"))
    effective["args"] = launch_args(original["args"], ARMS[arm])
    profile_index = effective["args"].index("--expert-profile") + 1
    effective["args"][profile_index] = str(profile)
    effective["args_written"] = effective["args"].copy()
    metadata = {"arm": arm, "build": build, "args": effective["args"], "stage": "isolated engine arm",
                "initial_profile_sha256": hashlib.sha256(profile.read_bytes()).hexdigest(),
                "env": {"STRATA_DECODE_TIMING": "1"} if args.try_profiler else {}}
    write_json(folder / "metadata.json", metadata)
    write_json(folder / "config.json", effective)
    origin = f"http://127.0.0.1:{args.port}"
    command = [str(python), str(server), "--engine", "strata", "--config", str(folder / "config.json"),
               "--port", str(args.port), "--offline"]
    env = os.environ | metadata["env"]
    started = monotonic()
    with (folder / "server.log").open("w", encoding="utf-8") as log:
        creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(command, cwd=server.parent.parent, stdout=log,
                                   stderr=subprocess.STDOUT, env=env, creationflags=creation)
        benchmark = None
        try:
            await ready(client, origin, process)
            metadata["startup_s"] = monotonic() - started
            write_json(folder / "metadata.json", metadata)
            replay = [sys.executable, "-m", "benchmarks.performance_audit", "--url", origin + "/v1",
                      "--output", str(folder / "trials.jsonl"), "--label", arm,
                      "--engine-metadata", str(folder / "metadata.json"),
                      "--repeats", str(args.repeats), "--token-cap", str(args.token_cap)]
            for case in args.case_ids:
                replay += ["--case", case]
            for profile_name in args.profiles:
                replay += ["--profile", profile_name]
            with (folder / "runner.log").open("w", encoding="utf-8") as runner_log:
                benchmark = subprocess.Popen(replay, stdout=runner_log, stderr=subprocess.STDOUT, creationflags=creation)
                while benchmark.poll() is None:
                    await asyncio.sleep(2)
                    state = await endpoint(client, primary, "/metrics")
                    if (state.get("live") or {}).get("state") != "unloaded":
                        raise InterruptedError("The primary model reloaded. Releasing the experiment GPU allocation.")
                if benchmark.returncode:
                    raise RuntimeError(f"Benchmark exited with code {benchmark.returncode}. See {folder / 'runner.log'}.")
        finally:
            if benchmark is not None:
                stop(benchmark)
            try:
                await endpoint(client, origin, "/unload", post=True)
            except httpx.HTTPError:
                pass
            finally:
                stop(process)
    print(f"{arm}: completed, startup {metadata['startup_s']:.1f}s", flush=True)


async def run(args):
    primary_config = ProviderConfig(base_url=args.primary)
    primary = primary_config.base_url.removesuffix("/v1")
    original = json.loads(args.config.read_text(encoding="utf-8-sig"))
    if original.get("run_config") or not all(key in original for key in ("exe", "args", "tokenizer")) \
            or "--expert-profile" not in original["args"]:
        raise ValueError("Use the installed single-engine config with an expert profile.")
    original_profile = Path(original["args"][original["args"].index("--expert-profile") + 1]).resolve()
    python = args.terminal.resolve() / ".venv" / "Scripts" / "python.exe"
    server = args.terminal.resolve() / "serve" / "server.py"
    build = json.loads((Path(original["exe"]).parent / "BUILD.json").read_text(encoding="utf-8-sig"))
    for path in (python, server, original_profile, Path(original["exe"])):
        if not path.is_file():
            raise FileNotFoundError(path)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", args.port))
    args.run_dir.mkdir(parents=True)
    shutil.copyfile(args.config, args.run_dir / "original-config.json")
    shutil.copyfile(original_profile, args.run_dir / "original-expert-profile.txt")
    selected = args.arms.copy()
    random.Random(args.order_seed).shuffle(selected)
    async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(120, connect=2)) as client:
        status = await endpoint(client, primary, "/metrics")
        live = status.get("live") or {}
        if live.get("state") in ACTIVE or live.get("queued"):
            raise RuntimeError("Primary model is busy. Wait for the current generation.")
        was_loaded = live.get("state") == "idle"
        failures = []
        try:
            await endpoint(client, primary, "/unload", post=True)
            for arm in selected:
                try:
                    await run_arm(args, client, primary, original, args.run_dir / "original-expert-profile.txt",
                                  python, server, arm, build)
                except InterruptedError:
                    raise
                except (RuntimeError, TimeoutError) as error:
                    failures.append(arm)
                    print(f"{arm}: failed: {error}", flush=True)
        finally:
            if was_loaded:
                await endpoint(client, primary, "/load", post=True)
        if failures:
            raise RuntimeError("Failed engine arms: " + ", ".join(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terminal", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--primary", default=ProviderConfig().base_url)
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--arm", choices=ARMS, action="append", required=True, dest="arms")
    parser.add_argument("--case", choices=cases(), action="append", dest="case_ids")
    parser.add_argument("--profile", choices=("direct", "direct-defaults"), action="append", dest="profiles")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--token-cap", type=int, default=384)
    parser.add_argument("--order-seed", type=int, default=24)
    parser.add_argument("--try-profiler", action="store_true")
    args = parser.parse_args()
    args.case_ids = args.case_ids or ["dog-essay", "long-code"]
    args.profiles = args.profiles or ["direct"]
    if len(set(args.arms)) != len(args.arms) or not 1 <= args.repeats <= 20 or not 1 <= args.token_cap <= 2048:
        parser.error("Use unique arms, 1–20 repeats and an output limit of 1–2048.")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()

