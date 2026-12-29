"""Local synthetic workloads, independent of chats and saved system prompts."""
import asyncio
import csv
from math import isfinite
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import Field
from .contracts import AppError, Contract, Generate, PromptMessage, Settings
from .harness import Harness
from .challenges import CASES, EXPECTED, grade
from . import sandbox, records
from .store import Store, now
from .capacity import memory


class Trial(Contract):
    suite: Literal["direct", "agent", "needle", "provider", "custom", "sweep", "effort", "challenge", "records"]
    approve_execution: bool=False
    repeats: int = Field(default=1, ge=1, le=10)
    tokens: int = Field(default=4096, ge=256, le=262144)
    prompt: str = Field(default="", max_length=8000)
    expected: str = Field(default="", max_length=1000)


def fixture(spec):
    if spec.suite == "agent":
        return ("Use calculate twice in sequence. First multiply 713 by 329. Then use that result in a second call to add 491. Return only the final integer.", "235068")
    if spec.suite == "custom":
        if not spec.prompt.strip() or not spec.expected.strip():
            raise AppError("Provide a prompt and exact expected answer.", 422)
        return spec.prompt, spec.expected.strip()
    if spec.suite == "needle":
        return ("The archive contains ordinary entries.\n" + " blue" * (spec.tokens // 2)
                + "\nThe archive key is MANGO-8427.\n" + " gray" * (spec.tokens // 2)
                + "\nReturn only the archive key.", "MANGO-8427")
    return ("Write the numbers from 1 to 50 in ascending order, separated by commas. No other text.",
            ",".join(map(str, range(1, 51))))


def public_metrics(record):
    if record.get("suite") not in ({"direct", "agent", "needle", "provider"} |
            {f"{name}-{arm}" for name in CASES for arm in ("stock","core")}):
        return None
    allowed = ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens", "tool_ms",
               "first_answer_ms", "decode_tokens_per_second", "prefill_tokens_per_second", "elapsed_ms", "rounds")
    return {"version": 1, "suite": record["suite"], "success": record.get("success") is True,
            "metrics": {k:round(record[k], 1) for k in allowed if type(record.get(k)) in (int,float) and 0 <= record[k] <= 1e9}}


def measured(value):
    return type(value) in (int,float) and 0 <= value <= 1e15 and isfinite(value)


def compare(rows):
    groups = {}
    for row in rows:
        if not row.get("batch"):
            continue
        group = groups.setdefault((row["batch"], row["suite"], row.get("target"), row["reasoning"],
                                   row.get("adapter"), row.get("model"), row.get("capacity")), [])
        group.append(row)
    summaries = []
    for trials in groups.values():
        first = trials[0]
        passed = [r for r in trials if r["success"]]
        summary = {k:first[k] for k in ("batch","suite","adapter","model","capacity","target","reasoning")}
        summary.update(attempts=len(trials), successes=len(passed))
        for metric in ("elapsed_ms","first_answer_ms","decode_tokens_per_second","input_tokens",
                       "output_tokens","cached_tokens","prefill_tokens_per_second","reasoning_tokens",
                       "draft_acceptance_percent","tool_ms","verification_ms","rounds","retries"):
            values = [r[metric] for r in passed if measured(r.get(metric))]
            if values:
                summary[metric] = dict(median=median(values), minimum=min(values), maximum=max(values), n=len(values))
        if passed:
            for key in ("elapsed_ms","output_tokens"):
                if all(measured(r.get(key)) for r in trials):
                    summary[key+"_per_success"] = round(sum(r[key] for r in trials)/len(passed), 2)
        summaries.append(summary)
    return summaries


class Lab:
    def __init__(self, store, harness):
        self.store, self.harness = store, harness
        self.task = None
        self.state = "idle"
        self.directory = store.path.parent / (store.path.stem + "-lab")
        self.progress = ""

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.state = "cancelled"
            self.harness.maintenance = False

    def history(self):
        with self.store.connection() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT document FROM trials ORDER BY rowid DESC LIMIT 500")]

    def report(self):
        rows = self.history()
        return dict(state=self.state, progress=self.progress, rows=rows, comparisons=compare(rows))

    def export(self):
        rows = self.history()
        if not rows:
            raise AppError("Run a trial before exporting.", 422)
        out = self.directory / uuid4().hex[:12]
        out.mkdir(parents=True)
        (out / "local.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        (out / "comparison.json").write_text(json.dumps(compare(rows), indent=2), encoding="utf-8")
        summary = [payload for r in rows if (payload := public_metrics(r))]
        (out / "synthetic.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        cols = ["suite","batch","adapter","capacity","target","reasoning","success","elapsed_ms","first_answer_ms","input_tokens","output_tokens","decode_tokens_per_second","rounds"]
        with (out/"local.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, cols, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        (out/"summary.md").write_text("|"+"|".join(cols)+"|\n|"+"---|"*len(cols)+"\n" +
            "".join("|"+"|".join(str(r.get(c,"")) for c in cols)+"|\n" for r in rows), encoding="utf-8")
        return str(out)

    async def run(self, spec, provider, config):
        try:
            prompt, expected = fixture(spec)
            models = await provider.list_models()
            saved = self.store.settings()
            model = next((m for m in models if m.id == saved.model or not saved.model), None)
            if not model:
                raise AppError("Select a loaded model.", 422)
            if spec.suite=="challenge":
                await self.challenge(spec,provider,config,model)
                self.state="completed"
                return
            if spec.suite in ("needle","records") and (not model.context or spec.tokens + 640 > model.context):
                raise AppError("Requested input plus output reserve exceeds the loaded context.", 422)
            settings = Settings(core_prompt=False, model=model.id, reasoning="instant" if "instant" in model.capabilities.reasoning else "default",
                                tool_permissions=(), verification="auto" if spec.suite=="agent" else "off", max_tokens=512, output="fixed")
            if spec.suite=="records":
                if spec.tokens<1024:
                    raise AppError("Choose a target of at least 1K.",422)
                settings=settings.model_copy(update={"max_tokens":48,"output":"fixed","temperature":0.0})
            arms = [(spec,settings)]
            if spec.suite=="sweep":
                arms = [(spec.model_copy(update={"suite":"needle","tokens":k*1024}),settings)
                        for k in (1,4,8,16,24,32,48,64,96,128,192,256)
                        if k*1024 <= spec.tokens and k*1024+640 <= (model.context or 0)]
                if not arms:
                    raise AppError("No targets fit within the loaded context and requested ceiling.",422)
            if spec.suite=="effort":
                arms = [(spec.model_copy(update={"suite":"direct"}),settings.model_copy(update={"reasoning":r}))
                        for r in model.capabilities.reasoning]
                if len(arms)<2:
                    raise AppError("The model does not advertise multiple effort levels.",422)
            batch = str(uuid4())
            for index,(arm,options) in enumerate(arms,1):
                prompt, expected = fixture(arm)
                if arm.suite=="records":
                    prompt,follow,expected,estimated=await records.prepare(provider,options,arm.tokens)
                for i in range(spec.repeats):
                    self.progress = f"{arm.suite} · configuration {index}/{len(arms)} · trial {i+1}/{spec.repeats}"
                    row = dict(id=str(uuid4()), batch=batch, adapter=config.kind, suite=arm.suite, created=now(),
                               target=arm.tokens if arm.suite in ("needle","records") else None, parameters=provider.generation_parameters(options),
                               model=model.id, capacity=model.context, reasoning=options.reasoning, trial=i+1,
                               success=False, prompt=prompt, expected=expected)
                    if arm.suite=="records":
                        row.update(follow=follow,estimated_prompt=estimated)
                    started=monotonic()
                    try:
                        async with asyncio.timeout(600):
                            await self.measure(row, provider, config, options)
                    except (AppError,TimeoutError) as exc:
                        row.update(success=False,grade=str(exc) or "Deadline exceeded",elapsed_ms=round((monotonic()-started)*1000,2))
                    with self.store.connection() as db:
                        db.execute("INSERT INTO trials VALUES(?,?)",(row["id"],json.dumps(row)))
            self.state = "completed"
        except asyncio.CancelledError:
            self.state = "cancelled"
            raise
        except AppError as e:
            self.state, self.progress = "failed", str(e)
        except Exception as e:
            self.state, self.progress = "failed", type(e).__name__
        finally:
            self.harness.maintenance = False

    challenge_cases = CASES
    assisted_only = False

    async def challenge(self,spec,provider,config,model):
        if not spec.approve_execution or "sandbox_python" not in self.store.settings().tool_permissions:
            raise AppError("Grant isolated Python for this comparison.",403)
        if reason:=await sandbox.availability():
            raise AppError(reason,422)
        if not model.capabilities.native_tools or "instant" not in model.capabilities.reasoning or (model.context or 0)<8192:
            raise AppError("The comparison needs a tool-capable model with 8K or more and instant effort.",422)
        batch=str(uuid4())
        for i in range(spec.repeats):
            for case,(prompt,checks) in self.challenge_cases.items():
                for assisted in ((True,False) if i%2 else (False,True)):
                    if self.assisted_only and not assisted:
                        continue
                    arm="core" if assisted else "stock"
                    self.progress=f"{case} · {arm} · {i+1}/{spec.repeats}"
                    budget=6400 if case=="orchard" else 2400 if checks else 512
                    settings=Settings(core_prompt=False, model=model.id,reasoning="instant",max_tokens=budget,output="fixed",
                        temperature=0.2,seed=728+i if model.capabilities.seed else None,
                        tool_permissions=("sandbox_python",) if assisted and checks else (),
                        verification="auto" if assisted else "off")
                    row=dict(id=str(uuid4()),batch=batch,adapter=config.kind,case=case,arm=arm,
                        suite=case+"-"+arm,created=now(),target=None,model=model.id,capacity=model.context,
                        reasoning=settings.reasoning,trial=i+1,success=False,prompt=prompt,expected="fixture",
                        parameters=provider.generation_parameters(settings),rounds=0)
                    row.update(deadline_seconds=240,output_limit=budget)
                    started=monotonic()
                    try:
                        async with asyncio.timeout(240):
                            await self.measure(row,provider,config,settings)
                            row["generation_ms"]=row["elapsed_ms"]
                            ok,detail=await grade(case,row["answer"])
                            row["answer_correct"]=bool(ok and row["finish"]=="stop")
                            row["success"]=row["answer_correct"] and row.get("status","complete")=="complete" and (case!="tools" or not assisted or
                                (row["successful_calls"]>=2 and row["rounds"]>=3))
                            row["grade"]=detail
                    except (AppError,TimeoutError) as exc:
                        row["grade"]=str(exc) or "Deadline exceeded"
                    row["elapsed_ms"]=round((monotonic()-started)*1000,2)
                    with self.store.connection() as db:
                        db.execute("INSERT INTO trials VALUES(?,?)",(row["id"],json.dumps(row)))

    async def measure(self, row, provider, config, settings):
        row["host_before"]=memory()
        try:
            if row["suite"]=="records":
                await records.measure(row,provider,settings)
            else:
                await self._measure(row,provider,config,settings)
        finally:
            row["host_after"]=memory()

    async def _measure(self,row,provider,config,settings):
        suite, prompt = row["suite"], row["prompt"]
        answer, finish, metrics = "", None, {}
        if suite in ("provider","needle") or row.get("arm")=="stock":
            start = monotonic()
            async for event in provider.stream([PromptMessage(role="user",content=prompt)],settings):
                if event.type=="answer":
                    if (event.text or "").strip():
                        row.setdefault("first_answer_ms",round((monotonic()-start)*1000,2))
                    answer += event.text or ""
                    row["answer"]=answer
                if event.type=="metrics":
                    metrics.update(event.metrics)
                if event.type=="finished":
                    finish = event.finish_reason
            row["rounds"] = 1
        else:
            with TemporaryDirectory() as tmp:
                scratch = Store(Path(tmp)/"lab.db")
                scratch.initialize(config)
                runner = Harness(scratch)
                chat = scratch.create().id
                async def connected():
                    return False
                checks=CASES[row["case"]][1] if row.get("case") else None
                action=Generate(content=prompt,settings=settings,verification_tests=checks,allow_execution=bool(checks),
                                tools=("calculate",) if suite=="agent" or row.get("case")=="tools" else ())
                start = monotonic()
                job = await runner.start(chat, action, provider, config, connected)
                try:
                    await asyncio.shield(job.task)
                finally:
                    if not job.task.done():
                        job.stop()
                        await asyncio.gather(job.task, return_exceptions=True)
                    row.update(answer=job.assistant.content,rounds=len(job.assistant.inference_rounds),
                               calls=[t.model_dump() for t in job.assistant.tool_runs])
                msg = job.assistant
                if row.get("case"):
                    row["verification"]=msg.verification_report.status if msg.verification_report else None
                    row["round_log"]=[r.model_dump() for r in msg.inference_rounds]
                answer, finish, metrics = msg.content, msg.finish_reason, msg.metrics
                if msg.verification_report:
                    row["retries"]=max(0,msg.verification_report.attempt-1)
                if not msg.inference_rounds and msg.tool_runs and msg.status=="complete":
                    row.update(input_tokens=0,output_tokens=0,route="local tool without inference")
                row.update(rounds=len(msg.inference_rounds), successful_calls=sum(t.ok for t in msg.tool_runs),
                           calls=[t.model_dump() for t in msg.tool_runs], status=msg.status)
        row.update(elapsed_ms=round((monotonic()-start)*1000,2),answer=answer,finish=finish)
        row.update({key:val.value for key,val in metrics.items()})
        if row.get("arm")=="stock" or suite in ("provider","needle"):
            try:
                async with asyncio.timeout(1):
                    row.update({k:v.value for k,v in (await provider.hardware_sample()).items()})
            except (TimeoutError,AppError,AttributeError):
                pass
        candidate = canonical_answer(suite, answer)
        row["success"] = bool(candidate and candidate == row["expected"] and finish=="stop" and row.get("status","complete")=="complete"
                              and (suite!="agent" or (row["successful_calls"]>=2 and row["rounds"]>=3)))


def canonical_answer(suite, answer):
    if suite in ("direct","provider"):
        return ",".join(part.strip() for part in answer.split(","))
    return answer.strip()


def failed_check(row):
    """Explain a mismatch without exposing prompts, answers or private grader output."""
    suite, case = row.get("suite"), row.get("case")
    if suite == "records":
        for index, turn in enumerate(row.get("turns", []), 1):
            if not turn.get("correct"):
                result = "output limit reached" if turn.get("finish") == "length" else "no exact, complete match"
                return f"Record lookup {index} · Expected an exact answer · Actual {result}."
        return "Record lookup · Expected two completed turns · Actual run incomplete."
    if row.get("answer_correct") or (suite == "agent" and (row.get("answer") or "").strip() == row.get("expected")):
        if row.get("status", "complete") != "complete":
            return "Completion check · Answer matched but the run did not complete."
        if suite == "agent" or (case == "tools" and row.get("arm") == "core"):
            return ("Tool sequence · Expected at least 2 successful calls and 3 rounds · "
                    f"Actual calls {row.get('successful_calls', 'unknown')} · Rounds {row.get('rounds', 'unknown')}.")
        return "Answer matched. The required completion check did not pass."
    if case in CASES and case not in EXPECTED:
        return {
            "Missing complete source.": "Source check · Expected complete code · No complete code block found.",
            "Entry point did not show the menu.": "Menu check · Expected PLAY and QUIT · One or both were missing.",
            "No persistent score file produced.": "Persistence check · Expected a score file · No file produced.",
        }.get(row.get("grade"), "Code check · Expected all isolated checks to pass. No passing result was recorded.")
    answer = row.get("answer")
    expected = EXPECTED.get(case, row.get("expected"))
    if isinstance(answer, str) and isinstance(expected, str) and expected:
        actual = canonical_answer(suite, answer)
        if actual == expected:
            return "Completion check · Answer matched, but no normal finish was recorded."
        pos = next((i for i, pair in enumerate(zip(actual, expected)) if pair[0] != pair[1]),
                   min(len(actual), len(expected)))
        return (f"Exact match · First difference at character {pos + 1}. "
                f"Expected {len(expected)} characters · Actual {len(actual)}.")
    return "No detailed check was saved. Run the trial again to collect results."


def routes(app, lab, provider_for, queue):
    @app.get("/api/lab/evidence/{trial}")
    async def evidence(trial: str):
        row = next((r for r in lab.history() if r.get("id") == trial), None)
        if not row:
            raise AppError("This trial is no longer in recent history.", 404)
        # Only on explicit local inspection. No prompt, private grader log or tool inputs.
        expected = EXPECTED.get(row.get("case"), row.get("expected"))
        def excerpt(value):
            if value is None:
                return "No record"
            text = str(value)
            return text[:4000] + ("… (excerpt)" if len(text) > 4000 else "")
        checks = [f"{c.get('name')} · {c.get('status')} · {c.get('error_code') or 'no error recorded'}"
                  for c in row.get("calls") or [] if isinstance(c, dict)]
        return "\n".join(["Expected", excerpt(expected), "", "Actual", excerpt(row.get("answer")),
                          "", f"Finish · {row.get('finish') or 'unknown'}",
                          f"Verification · {row.get('verification') or 'no recorded verdict'}", *checks])

    @app.get("/api/lab")
    async def history():
        report = lab.report()
        # Keep raw grading notes and provider errors private, as with prompts.
        for row in report["rows"]:
            if row.get("success"):
                continue
            if row.get("suite") == "records":
                row["failure"] = failed_check(row)
            elif "deadline" in str(row.get("grade", "")).lower():
                row["failure"] = "Expected completion within the time limit · Actual timeout."
            elif row.get("finish") == "length":
                row["failure"] = "Expected a complete answer · Actual output reached the token limit."
            elif row.get("finish") not in ("stop", None):
                row["failure"] = "Expected normal completion · Actual generation stopped early."
            elif not row.get("answer"):
                row["failure"] = "Expected an answer · Actual empty response. Check model availability and context capacity."
            else:
                row["failure"] = failed_check(row)
        report["rows"] = [{k:v for k,v in row.items() if k not in ("prompt","follow","answer","calls","expected","parameters","round_log","grade")} for row in report["rows"]]
        return report

    @app.post("/api/lab")
    async def start(spec: Trial):
        fixture(spec)
        if spec.suite=="challenge" and (not spec.approve_execution or "sandbox_python" not in lab.store.settings().tool_permissions):
            raise AppError("This suite requires an explicit isolated Python grant.",403)
        await queue.preempt()
        if lab.harness.busy:
            raise AppError("Finish the active request first.",409)
        config = lab.store.provider()
        provider = provider_for(config)
        lab.harness.maintenance = True
        lab.state, lab.progress = "running", spec.suite
        lab.task = asyncio.create_task(lab.run(spec,provider,config))
        return await history()

    @app.post("/api/lab/stop")
    async def stop():
        await lab.stop()
        return await history()

    @app.post("/api/lab/export")
    async def export():
        out=lab.export()
        return {"directory":out, "preview":(Path(out)/"synthetic.json").read_text(encoding="utf-8")}
