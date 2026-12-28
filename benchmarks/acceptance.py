"""Run the installed API with a private managed model, isolated guest and scratch chats."""
import asyncio
import json
import os
import secrets
import sys
from pathlib import Path
from time import monotonic
from zipfile import ZipFile

bundle=Path(sys.executable).resolve().parents[1]
assert (bundle/"Core.exe").is_file() and (bundle/"runtime.py").is_file()
sys.path.insert(0,str(bundle))
import httpx
from backend.app import create_app
from backend.network import enforce
from backend.managed import Manager
from backend.contracts import ProviderConfig
from backend.store import Store
from backend.challenges import CASES,grade


async def run():
    for key in tuple(os.environ):
        if key.startswith(("CORE_","WORKBENCH_")):
            del os.environ[key]
    enforce()
    os.environ["CORE_SESSION"]=secrets.token_urlsafe(32)
    root=Path("build/acceptance").resolve()
    root.mkdir(parents=True,exist_ok=False)
    store=Store(root/"private.sqlite3")
    store.initialize(ProviderConfig())
    store.save_engine_context(32768,set())
    manager=Manager(root)
    app=create_app(store.path,manager=manager)
    notes={}
    def save():
        Path("docs/acceptance.json").write_text(json.dumps(notes,indent=2))
    async with app.router.lifespan_context(app):
        async with asyncio.timeout(240):
            while manager.pending():
                await asyncio.sleep(.25)
        assert manager.state=="ready",manager.detail
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1",
                                    headers={"x-core-session":os.environ["CORE_SESSION"],"x-barnum-tool-events":"2"}) as c:
            status=(await c.get("/api/provider/status")).json()
            assert status["online"] and status["engine_context"]==32768
            notes["profiles"]=status["context_choices"]
            for key,budget in (("intervals",2400),("orchard",6400)):
                print("Started",key,flush=True)
                chat=(await c.post("/api/conversations")).json()["id"]
                url="/api/conversations/"+chat
                prompt,tests=CASES[key]
                started=monotonic()
                row={"success":False,"budget":budget,"fixture":key,"seed":728}
                notes[key]=row
                try:
                    async with asyncio.timeout(240):
                        response=await c.post(url+"/generate",json={"content":prompt,"verification_tests":tests,
                            "allow_execution":True,"settings":{"reasoning":"instant","max_tokens":budget,
                            "temperature":.2,"seed":728,"verification":"auto"}})
                        response.raise_for_status()
                        msg=(await c.get(url)).json()["messages"][-1]
                        events=[json.loads(l[6:])["type"] for l in response.text.splitlines() if l.startswith("data: ")]
                        row.update(finished=events[-1],deltas=events.count("answer_delta"),tools=len(msg["tool_runs"]),
                                   checked=(msg.get("verification_report") or {}).get("status"),
                                   rounds=len(msg["inference_rounds"]),metrics={k:v["value"] for k,v in msg["metrics"].items()})
                        if msg.get("has_artifact"):
                            art=url+"/artifacts/"+msg["id"]
                            evidence=(await c.get(art)).json()
                            row["history"]=[item["status"] for item in evidence["events"]]
                            path=(await c.post(art+"/export")).json()["directory"]
                            with ZipFile(path) as archive:
                                source=archive.read("candidate.py").decode()
                                row["export_matches"]=(archive.read("acceptance.py").decode()==tests and
                                    source.rstrip() in msg["content"] and evidence["files"]["candidate.py"]==source)
                        passed,detail=await grade(key,msg["content"])
                        row["independent_check"]=passed
                        row["success"]=bool(passed and row.get("export_matches") and row["checked"]=="verified"
                                            and row["finished"]=="generation_finished")
                except TimeoutError:
                    row["deadline"]=True
                row["elapsed_ms"]=round((monotonic()-started)*1000)
                save()
                print(key,row["success"],row.get("history"),flush=True)
    notes["owner_closed"]=manager.engine is None
    save()


if __name__=="__main__":
    asyncio.run(run())
