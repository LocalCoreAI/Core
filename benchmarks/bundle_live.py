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
    root=Path("build/challenge-checked").resolve()
    root.mkdir(parents=True,exist_ok=False)
    store=Store(root/"trials.sqlite3")
    config=ProviderConfig()
    store.initialize(config)
    store.save_engine_context(32768,set())
    manager=Manager(root)
    app=create_app(store.path,manager=manager)
    notes={}
    def save():
        Path("docs/bundle-live.json").write_text(json.dumps(notes,indent=2))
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
        lab.challenge_cases={k:lab.challenge_cases[k] for k in ("orchard","intervals")}
        lab.assisted_only=True
        provider=manager.route(app.state.inference,config,make_provider)
        for spec in [Trial(suite="challenge",repeats=2,approve_execution=True),
                     Trial(suite="records",tokens=4096,repeats=2),Trial(suite="records",tokens=12288,repeats=2)]:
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
        lab.export()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1",
                                     headers={"x-core-session":os.environ["CORE_SESSION"]}) as client:
            async def post(path,**data):
                response=await client.post("/api/"+path,json=data)
                response.raise_for_status()
                return response.json() if "event-stream" not in response.headers.get("content-type","") else None
            await post("tasks",operation="create",prompt="Output only the word CHERRY.",budget=64)
            async with asyncio.timeout(140):
                while True:
                    job=(await client.get("/api/tasks")).json()[0]
                    if job["state"] not in ("running","queued"):
                        break
                    await asyncio.sleep(.25)
            notes["scheduled"]=job["state"]=="completed" and job["result"].strip()=="CHERRY"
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
