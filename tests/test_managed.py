import asyncio
import json
import pytest
from backend import managed
from backend.contracts import AppError, ProviderConfig
from backend.engine_profiles import config_filename
from backend.store import Store


def test_only_default_endpoint_can_receive_private_key(tmp_path):
    manager=managed.Manager(tmp_path)
    manager.state="loading"
    with pytest.raises(AppError):
        manager.route(None,ProviderConfig(),None)
    assert manager.route(None,ProviderConfig(kind="openai"),None) is None
    manager.state="ready"
    manager.engine=managed.Engine(tmp_path,"test",tmp_path)
    dest,key=manager.route(None,ProviderConfig(),lambda _,config,key:(config.base_url,key))
    assert dest==manager.engine.url and key==manager.engine.key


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
        manager=managed.Manager(tmp_path,tmp_path)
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


def test_existing_provider_untouched(tmp_path):
    store=Store(tmp_path/"test.db")
    store.initialize(ProviderConfig(kind="openai"))
    manager=managed.Manager(tmp_path,tmp_path)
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
    manager=managed.Manager(tmp_path,tmp_path)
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
    manager=managed.Manager(tmp_path,tmp_path)
    name=config_filename(8192)
    shard=tmp_path/"demo-00001-of-00002.gguf"
    shard.touch()
    (tmp_path/name).write_text(json.dumps({"args":["--model",str(shard)],"exe":__file__}))
    manager.engine=managed.Engine(tmp_path,name,tmp_path)
    asyncio.run(manager.monitor())
    assert manager.engine.process is None and manager.state=="failed"
    assert "shard" in manager.detail
