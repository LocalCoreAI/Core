"""Live evaluation of the whole assistant against a running inference engine.

    python benchmarks/assistant.py --root SOURCE --engine http://127.0.0.1:PORT --key KEY --out results.json [--repeats 3] [--only id,id]

--root is the copy of Core to test, so two versions can be compared with the same cases, graders, engine and web pages.
Every number comes from a real model run. Nothing is simulated except the web, which is recorded once and replayed."""
import argparse
import asyncio
import ctypes
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import httpx  # noqa: E402
from assistant_cases import CASES, handbook, pictures  # noqa: E402

SETTINGS = dict(max_tokens=2048, context_window=32768, reasoning="high", optimization="speed", verbosity="auto", temperature=0.7, top_p=0.95,
                verification="auto", tool_permissions=["sandbox_python", "specialist", "web_search", "web_read"], web_approval="auto")


def truth(path):
    if path.is_file():
        return json.loads(path.read_text())
    agent = {"User-Agent": "Core/0.1 (Windows desktop app)"}
    get = lambda url: httpx.get(url, headers=agent, timeout=30, follow_redirects=True)  # noqa: E731
    found = dict(
        polystrata=next(r["tag_name"] for r in get("https://api.github.com/repos/simplexai-labs/PolyStrata/releases").json() if not r["prerelease"]),
        python=get("https://endoflife.date/api/python.json").json()[0]["latest"],
        rust=re.search(r'\[pkg\.rust\]\s*version = "(\d+\.\d+\.\d+)', get("https://static.rust-lang.org/dist/channel-rust-stable.toml").text)[1],
        when=time.strftime("%Y-%m-%d"))
    path.write_text(json.dumps(found, indent=1))
    return found


def run_code(answer, tests):
    """Run the answer's Python against fixed hidden tests inside Core's WebAssembly sandbox."""
    from backend.python_tool import python_blocks, python_checks
    for block in sorted(python_blocks(answer) or [], key=len, reverse=True):
        try:
            ok, _ = asyncio.run(python_checks(block, tests, {}))
        except Exception:
            ok = False
        if ok:
            return True
    return False


def peak_memory(process):
    """Peak working set of the backend in bytes (Windows)."""
    counters = (ctypes.c_size_t * 10)()
    call = ctypes.WinDLL("psapi").GetProcessMemoryInfo
    call.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)
    return counters[1] if call(int(process._handle), counters, ctypes.sizeof(counters)) else 0


class Core:
    def __init__(self, root, engine, key, folder, port, web):
        env = dict(os.environ, CORE_SESSION="bench", WORKBENCH_PROVIDER_URL=engine, WORKBENCH_PROVIDER_API_KEY=key, CORE_MANAGED="0",
                   WORKBENCH_DB=str(folder / "core.db"), CORE_DATA=str(folder), LOCALAPPDATA=str(folder), PYTHONDONTWRITEBYTECODE="1",
                   CORE_BENCH_ROOT=str(root), CORE_BENCH_WEB=str(web))
        # Start Python itself, not a virtual environment's launcher, so that its memory can be read.
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (*(path for path in sys.path if path.endswith("site-packages")), env.get("PYTHONPATH"))))
        self.process = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-B", "-m", "uvicorn", "assistant_app:create_app", "--factory", "--port", str(port), "--log-level", "error"],
                                        cwd=HERE, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"x-core-session": "bench", "x-barnum-tool-events": "2"}, timeout=400, trust_env=False)
        for _ in range(100):
            try:
                self.http.get("/api/health")
                break
            except httpx.HTTPError:
                time.sleep(.2)
        self.ok(self.http.put("/api/network", json={"mode": "local-first"}))
        self.base = self.http.get("/api/settings").json()

    @staticmethod
    def ok(reply):
        if not reply.is_success:
            raise RuntimeError(f"{reply.status_code} {reply.text[:300]}")
        return reply

    def close(self):
        self.http.close()
        self.process.terminate()
        self.process.wait()

    def turn(self, chat, text, images):
        started, first, done, asked = time.time(), None, None, set()
        with self.http.stream("POST", f"/api/conversations/{chat}/generate", json={"content": text, "ask_execution": True, "images": images}) as reply:
            if reply.status_code != 200:
                raise RuntimeError(f"{reply.status_code} {reply.read()[:300]}")
            for line in reply.iter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                for run in event.get("tool_runs") or []:
                    if run.get("approval") and run["approval"] not in asked:
                        asked.add(run["approval"])
                        httpx.post(f"{str(self.http.base_url).rstrip("/")}/api/generations/{event['generation_id']}/approval/{run['approval']}?allow=true",
                                   headers={"x-core-session": "bench"}, trust_env=False)
                if event["type"].startswith("generation_") and event.get("message"):
                    done = event["message"]
        metric = lambda name: (done["metrics"].get(name) or {}).get("value") or 0  # noqa: E731
        return dict(answer=done["content"], reasoning=done.get("reasoning") or "", status=done["status"], finish=done["finish_reason"], error=done.get("error"),
                    seconds=round(time.time() - started, 2), first_answer=round(metric("first_answer_ms") / 1000, 2),
                    input=int(metric("input_tokens")), cached=int(metric("cached_tokens")), output=int(metric("output_tokens")), thinking=int(metric("reasoning_tokens")),
                    rounds=int(metric("inference_rounds") or 1), verification=done.get("verification"),
                    tools=[dict(name=r["name"], ok=r["ok"], error=r.get("error_code"), inputs=json.dumps(r.get("inputs"))[:300], ms=round(r["duration_ms"]), bytes=len(r["output"]))
                           for r in done["tool_runs"]])

    def settle(self, settings):
        """Core names new chats in the background. Wait for that instead of counting it as a failure or as part of the answer time."""
        for _ in range(240):
            time.sleep(.25)
            reply = self.http.put("/api/settings", json=settings)
            if reply.status_code != 409:
                return self.ok(reply)
        raise RuntimeError("Core stayed busy for a minute")

    def case(self, case, facts, folder):
        settings = {**self.base, **SETTINGS, **case.settings}
        self.settle(settings)
        chat, turns = None, []
        for item in case.turns:
            text, options = item if isinstance(item, tuple) else (item, {})
            images = []
            if turns:
                self.settle(settings)
            if chat is None or options.get("new_chat"):
                chat = self.ok(self.http.post("/api/conversations", json={})).json()["id"]
                for name, body in case.documents if not turns else ():
                    self.ok(self.http.post(f"/api/conversations/{chat}/documents", json={"name": name, "body": handbook() if body == "@handbook" else body}))
                for name in case.images if not turns else ():
                    images.append(self.ok(self.http.post("/api/images", params={"name": name}, content=(folder / name).read_bytes())).json()["id"])
            turns.append(self.turn(chat, text, images))
        last = turns[-1]
        checks = case.grade(last["answer"], last, facts)
        used = [t["name"] for turn in turns for t in turn["tools"]]
        total = lambda key: sum(t[key] for t in turns)  # noqa: E731
        return dict(id=case.id, category=case.category, checks=checks, score=round(sum(checks.values()) / len(checks), 3), passed=all(checks.values()),
                    complete=last["status"] == "complete" and last["finish"] == "stop", seconds=round(total("seconds"), 2), first_answer=last["first_answer"],
                    input=total("input"), cached=total("cached"), output=total("output"), thinking=total("thinking"), rounds=total("rounds"), calls=len(used),
                    failed_calls=sum(not t["ok"] for turn in turns for t in turn["tools"]), wasted_calls=sum(name in case.wasted for name in used),
                    missing_tools=[n for n in case.needs if n not in used], turns=turns)


def summary(rows):
    groups = {"all": rows}
    for row in rows:
        groups.setdefault(row["category"], []).append(row)
    out = {}
    for name, items in groups.items():
        wins = sum(r["passed"] for r in items)
        per = lambda key: round(sum(r[key] for r in items) / wins, 1) if wins else None  # noqa: E731
        out[name] = dict(runs=len(items), passed=wins, score=round(100 * statistics.mean(r["score"] for r in items), 1), truncated=sum(not r["complete"] for r in items),
                         seconds=round(sum(r["seconds"] for r in items), 1), seconds_per_success=per("seconds"), output_per_success=per("output"),
                         thinking_per_success=per("thinking"), input_per_success=per("input"), first_answer_median=round(statistics.median(r["first_answer"] for r in items), 2),
                         calls=sum(r["calls"] for r in items), failed_calls=sum(r["failed_calls"] for r in items), wasted_calls=sum(r["wasted_calls"] for r in items),
                         missing_tools=sum(bool(r["missing_tools"]) for r in items))
    return out


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--root", type=Path, required=True)
    args.add_argument("--engine", required=True)
    args.add_argument("--key", default="")
    args.add_argument("--out", type=Path, required=True)
    args.add_argument("--work", type=Path, required=True)
    args.add_argument("--repeats", type=int, default=3)
    args.add_argument("--only", default="")
    args.add_argument("--port", type=int, default=8196)
    o = args.parse_args()
    o.work.mkdir(parents=True, exist_ok=True)
    if not (o.work / "error.png").is_file():
        pictures(o.work)
    facts = {**truth(o.work / "truth.json"), "run_code": run_code}
    rows, peak = [], 0
    for repeat in range(o.repeats):
        folder = o.work / f"{o.out.stem}-{time.time():.0f}"
        folder.mkdir()
        core = Core(o.root.resolve(), o.engine, o.key, folder, o.port, o.work / "web")
        try:
            for case in CASES:
                if o.only and case.id not in o.only.split(","):
                    continue
                try:
                    row = core.case(case, facts, o.work)
                except Exception as error:
                    row = dict(id=case.id, category=case.category, checks={"ran": False}, score=0, passed=False, complete=False, error=str(error)[:300], seconds=0, first_answer=0,
                               input=0, cached=0, output=0, thinking=0, rounds=0, calls=0, failed_calls=0, wasted_calls=0, missing_tools=[], turns=[])
                row["repeat"] = repeat + 1
                rows.append(row)
                peak = max(peak, peak_memory(core.process))
                missed = [k for k, v in row["checks"].items() if not v]
                print(f"{repeat+1} {row['id']:20} {'PASS' if row['passed'] else 'fail'} {row['seconds']:6.1f}s first {row['first_answer']:5.1f} in {row['input']:6} out {row['output']:5} "
                      f"think {row['thinking']:5} rounds {row['rounds']} calls {row['calls']} {'' if row['complete'] else 'INCOMPLETE '}{missed or ''} {row.get('error', '')}", flush=True)
                o.out.write_text(json.dumps(dict(settings=SETTINGS, truth={k: v for k, v in facts.items() if k != "run_code"}, backend_peak_mb=round(peak / 2**20),
                                                 summary=summary(rows), rows=rows), indent=1, ensure_ascii=False), encoding="utf8")
        finally:
            core.close()
    print(json.dumps(summary(rows), indent=1))


if __name__ == "__main__":
    main()
