"""Run with the extracted runtime/python.exe -I -B, from the Core source tree."""
import asyncio
import os
import secrets
import sys
import json
from pathlib import Path
from time import monotonic

bundle=Path(sys.executable).resolve().parents[1]
assert (bundle/"Core.exe").is_file() and (bundle/"runtime.py").is_file()
sys.path.insert(0,str(bundle))
import httpx
from backend.app import create_app
from backend.network import enforce
from backend.managed import Manager
from backend.contracts import ProviderConfig
from backend.store import Store
from backend.lab import Lab, Trial, compare
from backend.providers import make_provider
from backend.harness import Harness


async def run():
    for key in tuple(os.environ):
        if key.startswith(("CORE_","WORKBENCH_")):
            del os.environ[key]
    enforce()
    os.environ["CORE_SESSION"]=secrets.token_urlsafe(32)
    review_only="--review-only" in sys.argv
    root=Path("build/preview4-review" if review_only else "build/preview4-live").resolve()
    root.mkdir(parents=True,exist_ok=False)
    store=Store(root/"trials.sqlite3")
    config=ProviderConfig()
    store.initialize(config)
    # Use the default allocation in an isolated, fresh data directory.
    manager=Manager(root)
    app=create_app(store.path,manager=manager)
    notes={}
    def save():
        (root/"results.json").write_text(json.dumps(notes,indent=2))
    started=monotonic()
    async with app.router.lifespan_context(app):
        async with asyncio.timeout(240):
            while manager.pending():
                await asyncio.sleep(.25)
        assert manager.state=="ready",manager.detail
        notes.update(startup_ms=round((monotonic()-started)*1000),capacity=manager.allocation)
        save()
        print("Authenticated private engine ready",notes,flush=True)
        lab=Lab(store,Harness(store))
        lab.challenge_cases={k:lab.challenge_cases[k] for k in ("math","tools")}
        lab.assisted_only=False
        provider=manager.route(app.state.inference,config,make_provider)
        if not review_only:
            for spec in [Trial(suite="challenge",repeats=1,approve_execution=True)]:
                task=asyncio.create_task(lab.run(spec,provider,config))
                last=""
                while not task.done():
                    await asyncio.sleep(1)
                    if lab.progress!=last:
                        last=lab.progress
                        print(last,flush=True)
                await task
                print(lab.state,lab.progress,flush=True)
                rows=lab.history()
                for row in rows:
                    for key in ("answer","prompt","grade","round_log","calls","expected","follow"):
                        row.pop(key,None)
                notes["rows"]=rows
                notes["comparisons"]=compare(rows)
                save()
            export=Path(lab.export())
            public=json.loads((export/"synthetic.json").read_text())
            assert len(public)==4 and all(set(row)=={"version","suite","metrics","success"} for row in public)
            notes["sanitized"]=public
            save()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1",
                                     headers={"x-core-session":os.environ["CORE_SESSION"]}) as client:
            async def post(path,**data):
                response=await client.post("/api/"+path,json=data)
                response.raise_for_status()
                return response.json() if "event-stream" not in response.headers.get("content-type","") else None
            response=await client.put("/api/settings",json={"tool_permissions":["specialist","sandbox_python"]})
            response.raise_for_status()
            chat=(await post("conversations"))["id"]
            await post(f"conversations/{chat}/generate",content="Request an independent review of this sentence for ambiguity: I saw her duck. Report the result briefly.",
                       tools=["review_excerpt"],settings={"verification":"local","reasoning":"instant","max_tokens":1024},ask_execution=True)
            msg=(await client.get(f"/api/conversations/{chat}")).json()["messages"][-1]
            notes["review"]={"status":msg["status"],"tools":[(r["name"],r["ok"],r.get("error_code")) for r in msg["tool_runs"]],
                             "reasons":[r.get("finish_reason") for r in msg["inference_rounds"]]}
            save()
            project=(await post("projects",name="Dispatch",instructions="Return only the requested code."))["id"]
            first,second=[(await post("conversations?project="+project))["id"] for _ in range(2)]
            await post(f"conversations/{first}/documents?shared=true",name="card.txt",body="The south card key is ALPHA-679.")
            await post(f"conversations/{second}/generate",content="What is the south card key?",settings={"verification":"off","reasoning":"instant"})
            message=(await client.get("/api/conversations/"+second)).json()["messages"][-1]
            notes["retrieved"]="ALPHA-679" in message["content"] and "card.txt" in str(message["context"]["budget_notes"])
            save()
    notes["owner_closed"]=manager.engine is None
    save()
    print("Owner shutdown",notes["owner_closed"],flush=True)


if __name__=="__main__":
    asyncio.run(run())
