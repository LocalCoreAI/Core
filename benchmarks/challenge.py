"""Run fixed matched tasks locally. Raw generated code remains in build/ as JSON."""
import sys
import asyncio
import json
from pathlib import Path
import httpx
from backend.managed import Engine
from backend.contracts import ProviderConfig
from backend.providers import make_provider
from backend.store import Store
from backend.harness import Harness
from backend.lab import Lab, Trial, compare


async def main():
    parent=Path.cwd().parent
    repair="--repair" in sys.argv
    name="challenge-repair" if repair else "challenge"
    if "--checked" in sys.argv:
        name="challenge-checked"
    if "--paired" in sys.argv:
        name="challenge-paired"
    folder=Path("build",name).resolve()
    folder.mkdir(parents=True,exist_ok=True)
    if (folder/"trials.sqlite3").exists():
        raise RuntimeError("Preserve the existing records. Choose a fresh run directory.")
    engine=Engine(parent/"PolyStrata-poly.15/terminal","strata-qwen4-ud-iq4_xs-32k.json",folder,
                  parent/"PolyStrata/terminal/.venv/Scripts/python.exe")
    try:
        health=await engine.launch()
        print("Loaded",health["model"],health["max_context"],flush=True)
        config=ProviderConfig(base_url=engine.url)
        store=Store(folder/"trials.sqlite3")
        store.initialize(config)
        lab=Lab(store,Harness(store))
        if "--checked" in sys.argv:
            lab.challenge_cases={k:lab.challenge_cases[k] for k in ("orchard","intervals")}
            lab.assisted_only=True
        if repair:
            lab.challenge_cases={k:lab.challenge_cases[k] for k in ("orchard","intervals","math")}
            lab.assisted_only=True
        async with httpx.AsyncClient(trust_env=False,timeout=180) as client:
            provider=make_provider(client,config,engine.key)
            task=asyncio.create_task(lab.run(Trial(suite="challenge",repeats=2,approve_execution=True),provider,config))
            last=""
            while not task.done():
                await asyncio.sleep(1)
                if lab.progress!=last:
                    last=lab.progress
                    print(last,flush=True)
            await task
            print(lab.state,lab.progress,flush=True)
            assert lab.state=="completed"
            rows=lab.history()
            batch=rows[0]["batch"]
            rows=[r for r in rows if r["batch"]==batch]
            assert len(rows)==len(lab.challenge_cases)*(2 if lab.assisted_only else 4)
            lab.export()
            for row in rows:
                for key in ("prompt","answer","calls","grade","round_log"):
                    row.pop(key,None)
            Path("docs",name+".json").write_text(json.dumps(dict(rows=rows,comparisons=compare(rows)),indent=2))
            if "--checked" in sys.argv:
                for tokens in (4096,12288):
                    print("Dispatch ledger",tokens,flush=True)
                    await lab.run(Trial(suite="records",tokens=tokens,repeats=2),provider,config)
                    print(lab.state,lab.progress,flush=True)
                    assert lab.state=="completed"
                results=[r for r in lab.history() if r["suite"]=="records"]
                for row in results:
                    for key in ("prompt","answer","follow","expected"):
                        row.pop(key,None)
                Path("docs/poly15-records.json").write_text(json.dumps(results,indent=2))
                lab.export()
    finally:
        await engine.stop()


if __name__=="__main__":
    asyncio.run(main())
