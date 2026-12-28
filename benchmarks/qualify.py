"""Run the same local lab on a private, authenticated HIP process."""
import asyncio
import json
from pathlib import Path
import tempfile
import httpx
from backend.managed import Engine
from backend.contracts import ProviderConfig, PromptMessage, Settings
from backend.providers import make_provider
from backend.store import Store
from backend.harness import Harness
from backend.lab import Lab, Trial


async def main():
    parent=Path.cwd().parent
    folder=Path("build").resolve()
    engine=Engine(parent/"PolyStrata-poly.15/terminal","strata-qwen4-ud-iq4_xs-32k.json",folder,
                  parent/"PolyStrata/terminal/.venv/Scripts/python.exe")
    try:
        health=await engine.launch()
        print("Loaded",health["model"],health["max_context"],flush=True)
        config=ProviderConfig(base_url=engine.url)
        with tempfile.TemporaryDirectory() as work:
            store=Store(Path(work)/"lab.sqlite")
            store.initialize(config)
            lab=Lab(store,Harness(store))
            async with httpx.AsyncClient(trust_env=False,timeout=120) as client:
                assert (await client.get(engine.url+"/models")).status_code in (401,403)
                provider=make_provider(client,config,engine.key)
                models=await provider.list_models()
                assert any(m.id==health["model"] and m.context==32768 for m in models)
                for suite in ("provider","direct","agent","needle"):
                    await lab.run(Trial(suite=suite,repeats=2),provider,config)
                    print(suite,lab.state,lab.progress,flush=True)
                    assert lab.state=="completed"
                    Path("docs/poly15-lab.json").write_text(json.dumps(lab.history(),indent=2))
                history=[PromptMessage(role="user",content=" words"*1024+" My ticket is PINE-701. Reply only OK.")]
                checks=[]
                async def turn(effort,stop=False):
                    options=Settings(model=health["model"],max_tokens=512,reasoning=effort,temperature=0)
                    answer=""
                    metrics={}
                    stream=provider.stream(history,options)
                    try:
                        async for event in stream:
                            if event.type=="answer":
                                answer+=event.text
                                if stop:
                                    break
                            if event.metrics:
                                metrics.update({k:v.value for k,v in event.metrics.items()})
                    finally:
                        await stream.aclose()
                    checks.append(dict(effort=effort,aborted=stop,answer=answer,metrics=metrics))
                    return answer
                first=await turn("instant")
                history.extend([PromptMessage(role="assistant",content=first),PromptMessage(role="user",content="Return only my ticket.")])
                second=await turn("low")
                history[:]=[PromptMessage(role="user",content="Count to 500 in words.")]
                await turn("instant",True)
                history[:]=[PromptMessage(role="user",content="Reply only READY")]
                last=await turn("instant")
                Path("docs/poly15-turns.json").write_text(json.dumps(checks,indent=2))
                assert second.strip()=="PINE-701" and last.strip()=="READY"
    finally:
        await engine.stop()


if __name__=="__main__":
    asyncio.run(main())
