"""Measures Core as a complete agent and compares versions of it.

    python benchmarks/core_agent.py validate
        Proves without a model that the hidden checks pass good solutions and fail flawed ones.
    python benchmarks/core_agent.py run --version old=PATH --version new=PATH [--tasks a,b] [--held-out] [--repeats 2] --out FILE
        Runs every task with every version on the engine at --url. With --engine PROFILE.json it starts its own
        engine from that installed profile, with a private key, and stops it at the end.
    python benchmarks/core_agent.py report FILE
        Compares the versions in a result file.

A version is a folder with `backend` in it. Versions take turns, so that neither gets all the runs on a warm or a cold engine.
Each run has a new folder and profile. The hidden checks are written to disk only after the agent has stopped."""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import mean, median
from time import monotonic

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))
LIMIT = 1500


def all_tasks() -> list:
    """The small tasks and the larger projects."""
    try:
        from benchmarks.core_builds import BUILDS
        from benchmarks.core_projects import PROJECTS
        from benchmarks.core_tasks import TASKS
    except ImportError:
        from core_builds import BUILDS
        from core_projects import PROJECTS
        from core_tasks import TASKS
    return TASKS + PROJECTS + BUILDS


def place(files: dict, root: Path):
    for name, text in files.items():
        path = root / name
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")


def nothing(task) -> dict[str, bool]:
    """All checks as failed. A check that never got to run did not pass."""
    return dict.fromkeys(re.findall(r'^\s*check\("([^"]+)"', task.check, re.M), False)


def grade(task, root: Path, answer: str) -> dict[str, bool]:
    """Runs the hidden checks in their own process and folder."""
    with tempfile.TemporaryDirectory(prefix="core-grade-") as folder:
        script = Path(folder) / "hidden_check.py"
        script.write_text(task.check, encoding="utf-8")
        try:
            done = subprocess.run([sys.executable, str(script), str(root)], capture_output=True, timeout=180, stdin=subprocess.DEVNULL,
                                  env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
            text = done.stdout.decode("utf-8", "replace")
        except subprocess.TimeoutExpired as error:
            text = (error.stdout or b"").decode("utf-8", "replace")
    found = {name.split(":")[0] if state == "FAIL" and not re.match(r"(?:regression|security|scope):", name) else ":".join(name.split(":")[:2]) if state == "FAIL" else name: state == "PASS"
             for state, name in re.findall(r"^(PASS|FAIL) (.+?)\r?$", text, re.M)}
    found = nothing(task) | found
    if task.answer:
        found["scope: reply"] = bool(re.search(task.answer, answer.strip(), re.I))
    return found


def validate() -> int:
    wrong = 0
    for task in all_tasks():
        for kind, files, answer in (("good", task.good, task.good_answer), ("bad", task.bad, "")):
            with tempfile.TemporaryDirectory(prefix="core-bench-") as folder:
                root = Path(folder)
                place(task.files, root)
                place(files, root)
                result = grade(task, root, answer)
            failed = {name for name, ok in result.items() if not ok}
            missing = failed if kind == "good" else set(task.misses) - failed
            wrong += bool(missing)
            print(f"{'ok ' if not missing else 'BAD'} {task.id:16} {kind:4} {len(result) - len(failed)}/{len(result)}" + (f"  {sorted(missing)}" if missing else ""))
    return wrong


# One run, inside the version that is measured -------------------------------------------------------------------------

async def single(task, url: str, settings: dict, keep: str = "") -> dict:
    """Runs in a separate process whose `backend` is the measured version."""
    import httpx
    from backend.app import create_app
    from backend.contracts import ProviderConfig
    with tempfile.TemporaryDirectory(prefix="core-bench-", ignore_cleanup_errors=True) as folder:
        root, data = Path(folder) / "project", Path(folder) / "data"
        key = os.environ.pop("CORE_BENCH_KEY", "")
        # Commands of the agent inherit this environment. It must not lead them to the hidden checks.
        for name in ("PYTHONPATH", "CORE_BENCH_ROOT", "PYTHONUTF8"):
            os.environ.pop(name, None)
        if key:
            os.environ.update(WORKBENCH_PROVIDER_URL=url, WORKBENCH_PROVIDER_API_KEY=key)
        root.mkdir(), data.mkdir()
        place(task.files, root)
        app = create_app(data / "core.sqlite3")
        os.environ.pop("WORKBENCH_PROVIDER_API_KEY", None)
        async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost", timeout=None) as api:
            if url != ProviderConfig().base_url:
                (await api.put("/api/provider", json={"kind": "polystrata", "base_url": url})).raise_for_status()
            (await api.put("/api/settings", json=(await api.get("/api/settings")).json() | settings)).raise_for_status()
            chat = (await api.post("/api/conversations", json={"kind": "core", "folder": str(root), "access": "full"})).raise_for_status().json()["id"]
            asked, started = 0, monotonic()
            work = asyncio.create_task(api.post(f"/api/conversations/{chat}/generate", json={"content": task.prompt}))
            earlier = Path(folder) / "before-reading"
            while not work.done():
                await asyncio.wait({work}, timeout=.25)
                job = app.state.harness.job
                if job and not earlier.exists() and getattr(getattr(job.assistant, "work", None), "stage", "") == "checking":
                    # The same run right before the second reading. Comparing it with the end shows what the reading is worth.
                    at_reading = {"seconds": round(monotonic() - started, 1), "tokens": sum(int(r.metrics["output_tokens"].value) for r in job.assistant.inference_rounds if "output_tokens" in r.metrics)}
                    shutil.copytree(root, earlier)
                if gate := (await api.get("/api/approval")).json():
                    # Nobody is there to judge a risky step, so it is refused and counted.
                    asked += 1
                    await api.post(f"/api/generations/{gate['generation']}/approval/{gate['key']}?allow=false&remember=false")
                if monotonic() - started > LIMIT:
                    message = (await api.get(f"/api/conversations/{chat}")).json()["messages"][-1]
                    await api.post(f"/api/generations/{message['id']}/cancel")
            (await work).raise_for_status()
            message = (await api.get(f"/api/conversations/{chat}")).json()["messages"][-1]
        values = {name: metric["value"] for name, metric in message["metrics"].items()}
        runs = message["tool_runs"]
        if keep:
            shutil.copytree(root, keep, dirs_exist_ok=True)
            Path(keep + ".json").write_text(json.dumps(message, indent=1, ensure_ascii=False), encoding="utf-8")
        checks = grade(task, root, message["content"])
        before = {**at_reading, "checks": grade(task, earlier, message["content"])} if earlier.exists() else None
    return {
        "before_reading": before,
        "status": message["status"], "error": message["error"], "answer": message["content"], "checks": checks, "seconds": round(monotonic() - started, 1),
        "asked": asked, "tokens": values.get("output_tokens"), "reasoning": values.get("reasoning_tokens"), "input": values.get("input_tokens"),
        "uncached": values["input_tokens"] - values["cached_tokens"] if {"input_tokens", "cached_tokens"} <= set(values) else None,
        "rounds": len(message["inference_rounds"]), "tools": len(runs), "repeated": sum(run.get("error_code") == "repeated_call" for run in runs),
        "broken_calls": sum(run["status"] == "failed" and run.get("error_code") not in ("unsuccessful_result", "repeated_call", "denied") for run in runs),
        "recovered": (message.get("work") or {}).get("recovered"), "claimed": (message.get("work") or {}).get("verification"),
        "verification_ms": values.get("verification_ms"), "steps": [[run["name"], run.get("error_code"), run.get("phase")] for run in runs]}


async def own_engine(args) -> int:
    """Starts an engine the way Core does, measures, and always stops it again."""
    from backend.managed import Engine, home
    if "strata-poly" in subprocess.run(["tasklist"], capture_output=True, text=True, errors="replace").stdout:
        print("Another engine is running. Two of them share the graphics card and spoil every time. Stop it first.")
        return 3
    with tempfile.TemporaryDirectory(prefix="core-bench-engine-", ignore_cleanup_errors=True) as folder:
        engine = Engine(args.terminal or home(), args.engine, folder, args.engine_python)
        try:
            health = await engine.launch()
            print(f"Engine ready: {health.get('model')}, context {health.get('max_context')}", flush=True)
            args.url, args.key = engine.url, engine.key
            return await asyncio.to_thread(run, args)
        except RuntimeError as error:
            log = Path(folder) / "engine.log"
            print(f"The engine did not start: {error}\n" + (log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.is_file() else ""), flush=True)
            return 3
        finally:
            await engine.stop()
            print("Engine stopped.", flush=True)


def run(args) -> int:
    import httpx
    versions, extra = {}, {}
    for item in args.version:
        name, place = item.split("=", 1)
        place, _, more = place.partition("@")
        versions[name], extra[name] = place, json.loads(more) if more else {}
    for name, root in versions.items():
        if not (Path(root) / "backend" / "core_agent.py").is_file():
            sys.exit(f"{name}: no backend with Core in {root}")
    try:
        health = httpx.get(args.url.removesuffix("/v1") + "/health", timeout=3, trust_env=False).json()
    except (httpx.HTTPError, ValueError):
        print("No engine answers. Open Core or start the engine yourself, then run this again.")
        return 3
    wanted = set(args.tasks.split(",")) if args.tasks else None
    tasks = [task for task in all_tasks() if (task.id in wanted if wanted else task.held_out == args.held_out)]
    out = Path(args.out)
    results = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {"engine": health, "settings": args.settings, "runs": []}
    if results["settings"] != args.settings or results["engine"].get("model") != health.get("model"):
        sys.exit("That file was measured with another model or other settings. Choose a new file.")
    done = {(item["version"], item["task"], item["repeat"]) for item in results["runs"]}
    for repeat in range(args.repeats):
        for index, task in enumerate(tasks):
            order = list(versions.items())
            for name, root in order if (repeat + index) % 2 == 0 else reversed(order):
                if (name, task.id, repeat) in done:
                    continue
                env = {**os.environ, "CORE_MANAGED": "0", "PYTHONUTF8": "1", "PYTHONPATH": str(HERE), "CORE_BENCH_ROOT": str(Path(root).resolve()), "CORE_BENCH_KEY": args.key}
                for key in ("CORE_SESSION", "CORE_DATA", "WORKBENCH_DB"):
                    env.pop(key, None)
                with tempfile.TemporaryDirectory(prefix="core-bench-out-") as folder:
                    target = Path(folder) / "result.json"
                    code = subprocess.run([sys.executable, str(HERE / "core_agent.py"), "single", task.id, args.url, json.dumps(args.settings | extra[name]), str(target),
                                           str(Path(args.keep).resolve() / f"{task.id}-{name}-{repeat}") if args.keep else ""], env=env, cwd=folder).returncode
                    result = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {"status": "crashed", "error": f"exit {code}", "checks": nothing(task)}
                try:
                    alive = httpx.get(args.url.removesuffix("/v1") + "/health", timeout=20, trust_env=False).json().get("loaded", True)
                except (httpx.HTTPError, ValueError):
                    alive = False
                if not alive:
                    print(f"The engine stopped during {name} {task.id}. That run is not counted. Run the same command to go on.", flush=True)
                    return 3
                results["runs"].append({"version": name, "task": task.id, "category": task.category, "held_out": task.held_out, "simple": task.simple, "repeat": repeat, **result})
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
                passed = sum(result["checks"].values())
                print(f"{name:10} {task.id:16} {passed}/{len(result['checks'])}  {result.get('seconds')} s  {result.get('tokens')} tokens  {result.get('claimed') or ''}", flush=True)
    print(report(results))
    return 0


def report(results: dict) -> str:
    versions = list(dict.fromkeys(item["version"] for item in results["runs"]))
    lines = ["| | " + " | ".join(versions) + " |", "|---|" + "---:|" * len(versions)]

    def rate(items, kind):
        values = [ok for item in items for name, ok in item["checks"].items() if (name.startswith(kind) if kind else True)]
        return f"{100 * sum(values) / len(values):.0f}% of {len(values)}" if values else "—"

    def average(items, name, how=mean):
        values = [item[name] for item in items if item.get(name) is not None]
        value = how(values) if values else None
        return "—" if value is None else f"{value:,.0f}" if value >= 20 else f"{value:.1f}"

    def overclaimed(items):
        said = [item for item in items if item.get("claimed") == "independent"]
        return f"{sum(not all(item['checks'].values()) for item in said)} of {len(said)}" if said else "—"
    rows = {
        "Tasks with every hidden check passed": lambda v: f"{sum(bool(i['checks']) and all(i['checks'].values()) for i in v)} of {len(v)}",
        "Hidden checks passed": lambda v: rate(v, ""), "Existing behaviour kept": lambda v: rate(v, "regression"), "Security checks passed": lambda v: rate(v, "security"),
        "Instructions and scope kept": lambda v: rate(v, "scope"), "Runs that ended in an error": lambda v: str(sum(i["status"] != "complete" for i in v)),
        "Called verified although a hidden check fails": overclaimed, "Median seconds": lambda v: average(v, "seconds", median), "Generated tokens": lambda v: average(v, "tokens"),
        "Reasoning tokens": lambda v: average(v, "reasoning"), "Uncached input tokens": lambda v: average(v, "uncached"), "Requests to the model": lambda v: average(v, "rounds"),
        "Tool calls": lambda v: average(v, "tools"), "Repeated tool calls, total": lambda v: str(sum(i.get("repeated") or 0 for i in v)),
        "Failed tool calls, total": lambda v: str(sum(i.get("broken_calls") or 0 for i in v)), "Failures recovered from, total": lambda v: str(sum(i.get("recovered") or 0 for i in v)) if any(i.get("recovered") is not None for i in v) else "—",
        "Steps that needed the user, total": lambda v: str(sum(i.get("asked") or 0 for i in v)),
        "Passed checks per 1,000 generated tokens": lambda v: f"{1000 * sum(sum(i['checks'].values()) for i in v) / max(1, sum(i.get('tokens') or 0 for i in v)):.2f}",
        "Passed checks per minute": lambda v: f"{60 * sum(sum(i['checks'].values()) for i in v) / max(1, sum(i.get('seconds') or 0 for i in v)):.1f}",
        "Simple requests, seconds": lambda v: average([i for i in v if i["simple"]], "seconds")}
    grouped = {name: [item for item in results["runs"] if item["version"] == name] for name in versions}
    lines += [f"| {title} | " + " | ".join(work(grouped[name]) for name in versions) + " |" for title, work in rows.items()]
    lines += ["", "| Task | " + " | ".join(versions) + " |", "|---|" + "---:|" * len(versions)]
    for task in dict.fromkeys(item["task"] for item in results["runs"]):
        lines.append(f"| {task} | " + " | ".join(rate([i for i in grouped[name] if i["task"] == task], "") for name in versions) + " |")
    count = len(results["runs"]) // max(1, len(versions))
    return "\n".join(lines) + f"\n\n{count} runs for each version. Small samples of a sampled model: differences of a few checks are noise."


if __name__ == "__main__":
    if sys.argv[1:2] == ["single"]:
        # Only the measured version may answer to the name `backend`.
        measured = Path(os.environ["CORE_BENCH_ROOT"])
        sys.path[:] = [str(measured), *(entry for entry in sys.path if not (Path(entry or ".") / "backend").is_dir())]
        import backend
        assert Path(backend.__file__).is_relative_to(measured), backend.__file__
        chosen = next(item for item in all_tasks() if item.id == sys.argv[2])
        Path(sys.argv[5]).write_text(json.dumps(asyncio.run(single(chosen, sys.argv[3], json.loads(sys.argv[4]), sys.argv[6])), ensure_ascii=False), encoding="utf-8")
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate")
    runner = commands.add_parser("run")
    runner.add_argument("--version", action="append", required=True, help="name=folder, or name=folder@{settings as JSON}")
    runner.add_argument("--tasks")
    runner.add_argument("--held-out", action="store_true")
    runner.add_argument("--repeats", type=int, default=1)
    runner.add_argument("--url", default="http://127.0.0.1:8080/v1")
    runner.add_argument("--settings", type=json.loads, default={"reasoning": "high", "temperature": 0.7, "tool_permissions": []})
    runner.add_argument("--out", required=True)
    runner.add_argument("--keep", help="folder for the finished projects and full logs")
    runner.add_argument("--engine", help="file name of an installed engine profile to start")
    runner.add_argument("--terminal", help="the newest installed PolyStrata if left out")
    runner.add_argument("--engine-python", default=sys.executable, help="a Python with the packages of the engine, such as runtime/python.exe of an installed Core")
    runner.set_defaults(key="")
    commands.add_parser("report").add_argument("file")
    again = commands.add_parser("regrade", help="grade kept projects again after a check was corrected")
    again.add_argument("file")
    again.add_argument("keep")
    options = parser.parse_args()
    if options.command == "validate":
        sys.exit(validate())
    if options.command == "regrade":
        saved = json.loads(Path(options.file).read_text(encoding="utf-8"))
        ways = {item.id: item for item in all_tasks()}
        for item in saved["runs"]:
            source = Path(options.keep) / f"{item['task']}-{item['version']}-{item['repeat']}"
            with tempfile.TemporaryDirectory(prefix="core-bench-") as place_:
                shutil.copytree(source, Path(place_) / "project")
                item["checks"] = grade(ways[item["task"]], Path(place_) / "project", item.get("answer") or "")
        Path(options.file).write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
        print(report(saved))
        sys.exit(0)
    if options.command == "report":
        print(report(json.loads(Path(options.file).read_text(encoding="utf-8"))))
        sys.exit(0)
    sys.exit(asyncio.run(own_engine(options)) if options.engine else run(options))
