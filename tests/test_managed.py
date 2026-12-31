import asyncio
import json
import pytest
from backend import managed
from backend.contracts import AppError, ProviderConfig
from backend.engine_profiles import config_filename
from backend.store import Store


def test_only_default_endpoint_can_receive_private_key(tmp_path):
    manager=managed.Manager(tmp_path,engines=int)
    manager.state="loading"
    with pytest.raises(AppError):
        manager.route(None,ProviderConfig(),None)
    assert manager.route(None,ProviderConfig(kind="openai"),None) is None
    manager.state="ready"
    manager.engine=managed.Engine(tmp_path,"test",tmp_path)
    dest,key=manager.route(None,ProviderConfig(),lambda _,config,key:(config.base_url,key))
    assert dest==manager.engine.url and key==manager.engine.key


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(managed.graphics,"taken",lambda: 0)


def test_failed_switch_rolls_back_and_crash_retries_once(tmp_path,monkeypatch):
    class Child:
        def __init__(self):
            self.end=asyncio.Event()
        async def wait(self):
            await self.end.wait()

    started=[]
    async def launch(engine):
        started.append(engine.profile.name)
        if "16k" in engine.profile.name:
            raise RuntimeError()
        engine.process=Child()
        return {"max_context":8192}

    async def stop(engine):
        engine.process=None

    async def run():
        manager=managed.Manager(tmp_path,tmp_path,int)
        monkeypatch.setattr(managed.Engine,"launch",launch)
        monkeypatch.setattr(managed.Engine,"stop",stop)
        for n in (8192,16384):
            (tmp_path/config_filename(n)).write_text(json.dumps({"args":["--model", __file__],"exe":__file__}))
        manager.engine=managed.Engine(tmp_path,config_filename(8192),tmp_path)
        manager.task=asyncio.create_task(manager.monitor())
        await asyncio.sleep(.02)
        assert manager.state=="ready"
        with pytest.raises(AppError,match="restored"):
            await manager.change(16384)
        assert manager.state=="ready" and manager.allocation==8192
        for _ in range(2):
            manager.engine.process.end.set()
            await asyncio.sleep(.02)
        assert len(started)==4 and manager.state=="failed"
        await manager.close()
    asyncio.run(run())


def test_the_engine_starts_from_a_faster_copy():
    from backend.engine_profiles import tuned
    def args(tokens, *more, reserve="1024"):
        return {"args": ["--max-context", str(tokens), "--vram-reserve-mib", reserve, "--kv", "q8_0", *more], "env": {"STRATA_WDDM_MARGIN_MIB": "1024"}, "backend": "hip"}
    slow = args(262144, "--kv-block-cache")
    from backend.engine_profiles import KEEPING
    assert tuned(slow) == args(262144, *KEEPING, "--vram-pool", reserve="1024") and tuned(tuned(slow)) == tuned(slow) and "--kv-block-cache" in slow["args"]
    # Values someone chose for the memory of chats stay, and nothing of a chat goes to a file.
    own = args(262144, "--conversation-cache-mib", "0", "--vram-pool", reserve="512")
    assert tuned(own) == own and not any("dir" in arg or "disk" in arg for arg in KEEPING)
    # Very large sizes, settings made by hand and other profiles stay as they are.
    for profile in (args(409600, "--kv-block-cache"), args(131072, "--kv-block-cache", "1024"), args(131072, "--kv-block-cache", "--kv-block-stage-above", "0"), args(32768, "--kv-whole"), args(65536) | {"backend": "cuda"}, {}, {"args": None}):
        assert tuned(profile) is profile


def test_existing_provider_untouched(tmp_path):
    store=Store(tmp_path/"test.db")
    store.initialize(ProviderConfig(kind="openai"))
    manager=managed.Manager(tmp_path,tmp_path,int)
    asyncio.run(manager.start(store))
    assert manager.engine is None and manager.state=="external"

def test_memory_estimates_are_scoped(tmp_path, monkeypatch):
    from backend import capacity
    from backend.engine_profiles import config_filename
    import json
    monkeypatch.setattr(capacity,"memory",lambda: {"available_ram_mib":2048})
    config={"model_name":"qwen4-35b-a3b-ud-iq4_xs-32k","args":["--max-context","32768","--vram-reserve-mib","768","--basinkv"]}
    for n in (8192,32768):
        (tmp_path/config_filename(n)).write_text(json.dumps(config))
    notes=capacity.profile_notes(tmp_path,[8192,16384,32768])
    assert list(notes)==[32768]
    assert "Low memory" in notes[32768] and "358 MiB" in notes[32768]


def test_occupied_default_loopback_does_not_claim_server(tmp_path, monkeypatch):
    import socket
    monkeypatch.delenv("WORKBENCH_PROVIDER_API_KEY",raising=False)
    monkeypatch.delenv("CORE_MANAGED",raising=False)
    store=Store(tmp_path/"test.db")
    store.initialize(ProviderConfig())
    manager=managed.Manager(tmp_path,tmp_path,int)
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1",8080))
        except OSError:
            pytest.skip("Default port already occupied by an external provider")
        listener.listen()
        listener.settimeout(2)
        asyncio.run(manager.start(store))
        with listener.accept()[0] as peer:
            assert peer.recv(1)==b""
        assert manager.engine is None and manager.state=="external"
        asyncio.run(manager.close())
        with socket.create_connection(listener.getsockname(),2):
            pass


def test_missing_shard_fails_before_launch(tmp_path):
    manager=managed.Manager(tmp_path,tmp_path,int)
    name=config_filename(8192)
    shard=tmp_path/"demo-00001-of-00002.gguf"
    shard.touch()
    (tmp_path/name).write_text(json.dumps({"args":["--model",str(shard)],"exe":__file__}))
    manager.engine=managed.Engine(tmp_path,name,tmp_path)
    asyncio.run(manager.monitor())
    assert manager.engine.process is None and manager.state=="failed"
    assert "missing" in manager.detail and str(shard) in manager.detail


def test_large_contexts_are_added_once_and_keep_existing_files(tmp_path):
    from backend import capacity
    from backend.engine_profiles import DEFAULT_CONTEXT, LARGE, add_large
    base={"backend":"hip","arch":"qwen4exp","model_name":"qwen4-35b-a3b-ud-iq4_xs-32k","env":{"STRATA_WDDM_MARGIN_MIB":"1536"},
          "args":["--model","m.gguf","--max-context","32768","--vram-reserve-mib","1024","--kv-whole"]}
    assert add_large(tmp_path)==[]
    source=tmp_path/config_filename(32768)
    source.write_text(json.dumps(base))
    mine=tmp_path/config_filename(65536)
    mine.write_text("my own profile")
    before=source.read_bytes()
    assert add_large(tmp_path)==[n for n in LARGE if n!=65536]
    assert add_large(tmp_path)==[]
    assert source.read_bytes()==before and mine.read_text()=="my own profile"
    default=json.loads((tmp_path/config_filename(DEFAULT_CONTEXT)).read_text(encoding="utf-8"))
    assert default["args"][default["args"].index("--max-context")+1]=="409600"
    assert "--kv-block-cache" in default["args"] and "--kv-whole" not in default["args"]
    assert default["env"]=={"STRATA_WDDM_MARGIN_MIB":"1024"} and base["env"]["STRATA_WDDM_MARGIN_MIB"]=="1536"
    largest=json.loads((tmp_path/config_filename(1048576)).read_text(encoding="utf-8"))
    assert "--basinkv" in largest["args"] and "--kv-block-cache" not in largest["args"]
    notes=capacity.profile_notes(tmp_path,[409600,1048576])
    assert "4.6 GB" in notes[409600] and "5.8 GB" in notes[1048576]


def test_new_profiles_start_at_400k_and_fall_back(tmp_path, monkeypatch):
    tried=[]
    async def launch(engine):
        config=json.loads(engine.profile.read_bytes())
        size=int(config["args"][config["args"].index("--max-context")+1])
        tried.append(size)
        if size>32768:
            raise RuntimeError("no room")
        class Process:
            async def wait(self): await asyncio.sleep(30)
        engine.process=Process()
        return {"max_context":size}

    async def stop(engine): engine.process=None

    store=Store(tmp_path/"test.db")
    store.initialize(ProviderConfig())
    assert store.engine_context()==409600
    (tmp_path/config_filename(32768)).write_text(json.dumps({"backend":"hip","arch":"qwen4exp","exe":__file__,
        "model_name":"qwen4-35b-a3b-ud-iq4_xs-32k","args":["--model",__file__,"--max-context","32768"]}))
    monkeypatch.setattr(managed.Engine,"launch",launch)
    monkeypatch.setattr(managed.Engine,"stop",stop)
    monkeypatch.delenv("CORE_MANAGED",raising=False)
    monkeypatch.delenv("WORKBENCH_PROVIDER_API_KEY",raising=False)
    class Vacant(managed.socket.socket):
        def connect_ex(self,_): return 1

    async def run():
        manager=managed.Manager(tmp_path,tmp_path,int)
        with monkeypatch.context() as patch:
            patch.setattr(managed.socket,"socket",Vacant)
            await manager.start(store)
        await asyncio.wait_for(ready(manager),5)
        assert tried==[409600,32768]
        assert manager.allocation==32768 and "did not load" in manager.notice
        assert 409600 in manager.choices()
        await manager.close()

    async def ready(manager):
        while manager.state!="ready": await asyncio.sleep(.01)
    asyncio.run(run())


def test_a_second_engine_waits_for_the_first(tmp_path, monkeypatch):
    """Two copies of the model at once leave the second one without VRAM until it is closed."""
    from types import SimpleNamespace
    running, seen = [1,1,0], []
    rest = asyncio.sleep
    monkeypatch.setattr(managed.asyncio,"sleep",lambda seconds: rest(0))
    manager=managed.Manager(tmp_path,tmp_path,lambda: running.pop(0))
    name=config_filename(8192)
    model=tmp_path/"demo.gguf"
    model.touch()
    (tmp_path/name).write_text(json.dumps({"args":["--model",str(model)],"exe":__file__}))

    async def launch():
        seen.append((list(running),manager.detail))
        raise RuntimeError
    manager.engine=SimpleNamespace(own=False,profile=tmp_path/name,launch=launch)
    asyncio.run(manager.watch())
    assert seen==[([],"Loading local model… Your chats are available.")]


def test_a_core_opened_by_an_installer_says_how_to_reach_the_model(tmp_path, monkeypatch):
    name=config_filename(8192)
    (tmp_path/name).write_text(json.dumps({"args":["--model",str(tmp_path/"linked/demo.gguf")],"exe":__file__}))
    manager=managed.Manager(tmp_path,tmp_path,int)
    manager.engine=managed.Engine(tmp_path,name,tmp_path)
    monkeypatch.setattr(managed.system,"linkless",lambda: True)
    asyncio.run(manager.monitor())
    assert manager.state=="failed" and "Start menu" in manager.detail


class Child:
    def __init__(self):
        self.end=asyncio.Event()
    async def wait(self):
        await self.end.wait()


def renewing(tmp_path,monkeypatch,check,sizes=((9000,12000),(12000,14000)),fail=()):
    """A manager with a pretend engine and card. `sizes`: what the engine and all programs hold after each start, in MiB."""
    starts=[]

    async def launch(engine):
        starts.append((engine.port,engine.key))
        if len(starts) in fail:
            raise RuntimeError()
        engine.process,engine.spare=Child(),2048
        return {"max_context":8192}

    async def stop(engine):
        if engine.process:
            engine.process.end.set()
            await asyncio.sleep(0)
            engine.process=None

    async def settled():
        pass

    def usage(self):
        own,taken=sizes[min(len(starts),len(sizes))-1]
        return managed.graphics.Use(16304,taken,own)

    async def run():
        monkeypatch.setattr(managed.Engine,"launch",launch)
        monkeypatch.setattr(managed.Engine,"stop",stop)
        monkeypatch.setattr(managed,"settled",settled)
        monkeypatch.setattr(managed.Manager,"usage",usage)
        manager=managed.Manager(tmp_path,tmp_path,int)
        (tmp_path/config_filename(8192)).write_text(json.dumps({"args":["--model",__file__],"exe":__file__}))
        manager.begin(managed.Engine(tmp_path,config_filename(8192),tmp_path))
        await asyncio.sleep(.02)
        assert manager.state=="ready"
        try:
            await check(manager,starts)
        finally:
            await manager.close()
    asyncio.run(run())


def test_freed_vram_is_taken_between_two_requests_of_a_task(tmp_path,monkeypatch):
    async def check(manager,starts):
        async with manager.turn(True):
            for _ in range(managed.LASTING-1):
                await manager.measure()
            assert not manager.wanted() and manager.room==0, "it has to last"
            await manager.measure()
            assert manager.room==16304-12000-2048 and not manager.wanted(), "never while the engine writes"
            async with manager.turn(True):
                pass
            assert len(starts)==1
        async with manager.turn(False):
            assert len(starts)==1, "a question about its state is no reason"
        manager.hold=lambda: True
        async with manager.turn(True):
            assert len(starts)==1, "Pilot is not held up"
        manager.hold=lambda: False
        turns=[manager.turn(True) for _ in range(3)]
        await asyncio.gather(*(turn.__aenter__() for turn in turns))
        assert len(starts)==2 and starts[0]==starts[1], "one new start, at the same address with the same key"
        assert manager.state=="ready" and manager.active==3
        for turn in turns:
            await turn.__aexit__(None,None,None)
        for _ in range(managed.LASTING):
            await manager.measure()
        assert manager.room==256 and not manager.wanted()
        manager.engine.process.end.set()
        await asyncio.sleep(.02)
        assert len(starts)==3 and manager.state=="ready", "a crash is still noticed"
    renewing(tmp_path,monkeypatch,check)


def test_a_new_start_without_a_gain_is_not_repeated(tmp_path,monkeypatch):
    async def check(manager,starts):
        for _ in range(3):
            for _ in range(managed.LASTING):
                await manager.measure()
            async with manager.turn(True):
                pass
        assert len(starts)==2 and manager.rest > managed.monotonic()+3000
    renewing(tmp_path,monkeypatch,check,sizes=((9000,12000),(9000,12000)))


def test_a_failed_new_start_falls_back_to_the_usual_one(tmp_path,monkeypatch):
    async def check(manager,starts):
        for _ in range(managed.LASTING):
            await manager.measure()
        async with manager.turn(True):
            assert len(starts)==3 and manager.state=="ready"
    renewing(tmp_path,monkeypatch,check,fail=(2,))


def test_only_an_engine_with_a_fixed_pool_starts_again(tmp_path):
    engine=managed.Engine(tmp_path,"x",tmp_path)
    args=["--vram-reserve-mib","1024","--vram-pool"]
    assert engine.leaves({"backend":"hip","args":args,"env":{"STRATA_WDDM_MARGIN_MIB":"1024"}})==2048
    assert engine.leaves({"backend":"hip","args":args[:2]}) is None and engine.leaves({"backend":"cuda","args":args}) is None


def test_requests_pass_through_the_turn(tmp_path):
    import httpx
    from contextlib import asynccontextmanager
    from backend.providers import make_provider
    seen=[]

    @asynccontextmanager
    async def turn(writes):
        seen.append(writes)
        yield
        seen.append("done")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200,json={"data":[]}) if r.method=="GET" else httpx.Response(200,text="data: [DONE]\n\n",headers={"content-type":"text/event-stream"}))) as client:
            provider=make_provider(client,ProviderConfig())
            provider.turn=turn
            await provider._json("GET",provider.origin+"/health")
            assert [e async for e in provider._events("/responses",{})]==[]
    asyncio.run(run())
    assert seen==[False,"done",True,"done"]


def test_a_full_card_makes_the_engine_give_vram_back(tmp_path,monkeypatch):
    async def check(manager,starts):
        for _ in range(managed.LASTING-1):
            await manager.measure()
        assert not manager.tight, "it has to last"
        await manager.measure()
        assert manager.tight and manager.room==0
        async with manager.turn(True):
            assert len(starts)==2
        assert managed.monotonic() < manager.rest <= managed.monotonic()+managed.REST, "it helped, so the next change may follow soon"
        for _ in range(managed.LASTING):
            await manager.measure()
        assert not manager.tight and not manager.wanted()
    renewing(tmp_path,monkeypatch,check,sizes=((12000,16200),(8000,14600)))


def test_the_two_margins_together_leave_two_gigabytes():
    from backend.engine_profiles import tuned

    def reserve(value,margin):
        args=tuned({"backend":"hip","args":["--max-context","262144","--vram-reserve-mib",value],"env":{"STRATA_WDDM_MARGIN_MIB":margin}})["args"]
        return args[args.index("--vram-reserve-mib")+1]
    assert reserve("1024","1024")=="1024", "less made Windows move the engine to system memory"
    assert reserve("1024","1536")=="512" and reserve("768","768")=="768"
    assert reserve("2048","1024")=="2048" and reserve("300","1024")=="300", "chosen by hand"
    assert tuned({"backend":"hip","args":["--max-context","8192"]})["args"][-1]=="--vram-pool"


def test_an_engine_that_windows_moved_to_system_memory_starts_again(tmp_path,monkeypatch):
    async def check(manager,starts):
        usage=managed.graphics.Use(16304,14600,9000,2100)
        monkeypatch.setattr(managed.Manager,"usage",lambda self: usage)
        for _ in range(managed.LASTING-1):
            await manager.measure()
        assert not manager.tight, "it has to last"
        await manager.measure()
        assert manager.tight and manager.wanted()
        usage=managed.graphics.Use(16304,14600,9000,700)
        await manager.measure()
        assert not manager.tight, "a few hundred MiB are always there"
    renewing(tmp_path,monkeypatch,check)
