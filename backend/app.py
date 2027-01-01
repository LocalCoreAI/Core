import asyncio
import json
import logging
import os
import secrets
from . import artifacts, bring, cloud as cloud_module, starter as starter_module, connectors, create, learn, plugins, core_agent, core_git, core_tools, files, images, knowledge, lab, memory, own_engine, pilot as pilot_module, resources, speech as speech_module, tasks, transfer, vision, voice as voice_module
from .scheduler import BackgroundQueue
from collections.abc import Callable
from datetime import datetime
from contextlib import aclosing, asynccontextmanager, suppress
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .contracts import (
    AppError, ContextChange, ContextChanged, Conversation, CoreChange, FoundServer, GitBranch, GitCommit, GitFile, NewConversation, ConversationDetail, ConversationTitle,
    Generate, GenerationEvent, HistorySearch, Message, NetworkChange, PromptMessage, ProviderConfig, ProviderStatus, Said, Settings, ToolAvailability, UsageDay, UsageWindow,
)
from .engine_profiles import SUPPORTED_PROFILES as PROFILES
from .harness import Harness, prepare
from .llama import LlamaProvider
from .vault import Vault
from .providers import InferenceProvider, PolyStrataProvider, make_provider
from .store import Store
from .tool_registry import ToolRegistry
from .tools import DISCOVER, REGISTRY


ROOT = Path(__file__).resolve().parents[1]
ProviderFactory = Callable[[httpx.AsyncClient, ProviderConfig, str], InferenceProvider]


# Where the usual programs listen.
SERVERS = (("Ollama", 11434), ("LM Studio", 1234), ("Local server", 8080), ("Jan", 1337), ("KoboldCpp", 5001), ("Local server", 8000))


def create_app(
    database: Path | None = None, *, factory: ProviderFactory = make_provider,
    transport: httpx.AsyncBaseTransport | None = None, registry: ToolRegistry = REGISTRY, manager=None,
) -> FastAPI:
    store = Store(database or Path(os.environ.get("WORKBENCH_DB", ROOT / ".data/workbench.sqlite3")))
    default_provider = ProviderConfig(base_url=os.environ.get("WORKBENCH_PROVIDER_URL", ProviderConfig().base_url))
    key = os.environ.get("WORKBENCH_PROVIDER_API_KEY", "")
    registry = ToolRegistry(registry.tools.values())        # connectors and plugins add to the one of this app only
    harness = Harness(store, registry=registry)

    workspace = lab.Lab(store, harness)
    queue = BackgroundQueue(store, lambda: harness.busy or bool(manager and manager.pending()))
    token = os.environ.get("CORE_SESSION")
    if database is None and not token:
        token = secrets.token_urlsafe(32)

    parts = resources.Resources()
    speech = parts.add(speech_module.Speech(store))
    speaker = parts.add(voice_module.Voice(store))

    async def tidy():
        """Helpers that nobody uses give their memory back."""
        await asyncio.to_thread(app.state.studio.tidy)
        while True:
            await asyncio.sleep(20)
            with suppress(OSError):
                await parts.sweep()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.getLogger("uvicorn.error.workbench").setLevel(logging.INFO)
        store.initialize(default_provider)
        async with httpx.AsyncClient(
            trust_env=False, follow_redirects=False, transport=transport,
            # A 400K prompt can take minutes to read before the first word. Stop still works.
            timeout=httpx.Timeout(connect=4, read=1800, write=30, pool=5),
        ) as client:
            app.state.inference = client
            app.state.harness = harness
            if manager:
                await manager.start(store)
            queue.start(run_title, (lambda row: tasks.run(row, store, harness, provider_for)) if tasks.enabled() else None)
            sweeper = asyncio.create_task(tidy())
            app.state.early = None
            shelf.refresh()
            await hub.start()
            loaded()
            try:
                yield
            finally:
                sweeper.cancel()
                if app.state.early:
                    app.state.early.cancel()
                await learner.close()
                await hub.close()
                await clouds.account.cancel()
                await app.state.puller.close()
                await pilot.close()
                await parts.close()
                await workspace.stop()
                await queue.close()
                if harness.job is not None:
                    job = harness.job
                    job.stop()
                    if job.task:
                        await job.task
                await harness.programs.close()

                if manager:
                    await app.state.getter.close()
                    await manager.close()

    app = FastAPI(title="Core", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def privacy_headers(request: Request, call_next):
        if token and not secrets.compare_digest(request.headers.get("x-core-session", "").encode(), token.encode()):
            return JSONResponse({"detail": "Session required."}, status_code=401)
        origin = request.headers.get("origin")
        limit = images.LIMIT if request.url.path == "/api/images" else files.LIMIT if request.url.path.endswith("/files") else 2_000_000
        if request.headers.get("content-length","0").isdigit() and int(request.headers.get("content-length","0")) > limit:
            return JSONResponse({"detail":f"Request exceeds {limit // 1_000_000} MB."}, status_code=413)
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "This browser origin cannot change Core data."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        else:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'"
            )
        return response

    @app.exception_handler(AppError)
    async def application_error(_request: Request, error: AppError):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, error: RequestValidationError):
        field = ".".join(str(part) for part in error.errors()[0]["loc"] if part != "body")
        return JSONResponse({"detail": f"Check the value for {field or 'the request'}."}, status_code=422)

    clouds = cloud_module.Cloud(Vault(store.path.parent))

    hub = app.state.hub = connectors.Hub(store, registry, Vault(store.path.parent), lambda: app.state.inference)
    shelf = app.state.shelf = plugins.Shelf(store, registry, hub)
    registry.services = hub.offered
    studio = app.state.studio = create.Studio(store, lambda: app.state.inference, Vault(store.path.parent))
    registry.tools["create_image"] = create.tool(studio)

    def provider_for(config: ProviderConfig) -> InferenceProvider:
        if config.remote:
            return clouds.provider(app.state.inference, config)
        if manager and (owned := manager.route(app.state.inference,config,factory)):
            return owned
        # The optional key belongs only to the operator-configured endpoint.
        return factory(app.state.inference, config, key if config.base_url == default_provider.base_url else "")

    def editable():
        learner.drop()
        if harness.busy:
            raise AppError("Wait for the current generation or model change before making this change.", 409)

    def storable():
        """Sources are only stored. Naming a chat in the background is no reason to refuse them."""
        if harness.busy and not harness.naming:
            raise AppError("Wait for the current reply or model change before changing sources.", 409)

    async def get_provider_status(provider: InferenceProvider) -> ProviderStatus:
        models = await provider.list_models()
        status = ProviderStatus(online=True, models=models, detail=None if models else "No models were listed.")
        if isinstance(provider, PolyStrataProvider):
            try:
                if manager and manager.state=="ready" and provider.base_url==manager.engine.url:
                    from .capacity import profile_notes
                    status.engine_context,status.context_choices=manager.allocation, manager.choices()
                    status.detail=manager.notice or status.detail
                    status.context_notes=profile_notes(manager.terminal,status.context_choices)
                else:
                    status.engine_context, status.context_choices = await provider.context_options()
            except AppError:
                pass
        elif runs_file(provider):
            status.engine_context, status.context_choices = manager.allocation, await asyncio.to_thread(manager.choices)
            status.detail = manager.notice or status.detail
        return status

    def runs_file(provider) -> bool:
        """The engine is llama.cpp with a model file, started by Core."""
        return bool(manager and manager.state == "ready" and manager.engine.own and provider.base_url == manager.engine.url)

    def keeps(provider) -> bool:
        """The engine keeps what it has read, so a request that goes on from there starts at once."""
        return isinstance(provider, PolyStrataProvider) or getattr(provider, "known", False)

    async def read_early():
        """Lets the engine read what every new chat begins with, once the model is loaded. The first message then starts as fast as later ones."""
        with suppress(AppError, OSError, httpx.HTTPError):
            provider = provider_for(store.provider())
            if harness.busy or pilot.running:
                return
            saved = store.settings()
            models = await provider.list_models()
            if not keeps(provider):
                return
            model = next((m for m in models if m.id == saved.model), None if saved.model else next(iter(models), None))
            if model is None:
                return
            if saved.memory != "off":
                saved = saved.model_copy(update={"tool_permissions": (*(p for p in saved.tool_permissions if p != "documents"), "memory")})
            hello = Message(id="early", role="user", content="Hello", created_at=datetime.now().astimezone().isoformat())
            plan = await prepare(provider, model, [hello], saved, None, registry=registry)
            brief = plan.settings.model_copy(update={"max_tokens": 1})
            async with aclosing(provider.stream_with_tools(plan.messages, brief, tuple(tool.spec() for tool in plan.tools), allow_calls=True)) as events:
                async for _ in events:
                    pass

    async def when_loaded():
        for _ in range(900):
            if manager.state in ("ready", "external", "failed"):
                break
            await asyncio.sleep(1)
        if manager.state == "ready":
            await asyncio.sleep(1)
            await read_early()

    app.state.read_early = read_early

    def loaded():
        """Once more after another engine or model was chosen."""
        if app.state.early:
            app.state.early.cancel()
        app.state.early = asyncio.create_task(when_loaded()) if manager else None

    async def title_inside(conversation_id: str, provider: InferenceProvider, model: str) -> str | None:
        """Asks at the end of the chat itself. A request of its own would push the chat out of the engine's memory, and the next reply would read everything again."""
        sent, harness.sent = harness.sent, None
        if not keeps(provider) or not sent or sent[0] != conversation_id or sent[2].model != model:
            return None
        _, said, settings, tools = sent
        provider.pictures = await asyncio.to_thread(images.load, store, [image.id for item in said for image in getattr(item, "images", ())])
        ask = PromptMessage(role="user", content=(
            "Name this chat for the sidebar: the topic of my first message in 3 to 7 words. Keep the language that message is written in, do not translate. "
            "Do not answer it again and do not call a tool. Output only the title."))
        chosen = settings.model_copy(update={"max_tokens": 160, "temperature": .2} | ({"reasoning_budget_tokens": 24} if settings.reasoning != "instant" else {}))
        title = ""
        async with aclosing(provider.stream_with_tools([*said, ask], chosen, tools, allow_calls=True)) as events:
            async for event in events:
                if event.type == "answer":
                    title += event.text or ""
        title = " ".join(title.split()).strip("`*\"'“”‘’# ").removesuffix(".")
        return title if 1 <= len(title) <= 72 and len(title.split()) <= 12 else None

    async def summarize_title(conversation_id: str, provider: InferenceProvider, model: str = "") -> bool:
        generate_title = getattr(provider, "summarize_title", None)
        source = store.title_source(conversation_id) if generate_title is not None else None
        if source is None or harness.busy:
            return False
        first_id, prompt = source
        quoted = json.dumps(prompt[:1600], ensure_ascii=False)
        messages = [PromptMessage(role="user", content=(
            "Summarize the topic of the following quoted message for a chat sidebar. Do not answer it.\n"
            f"{quoted}\n\nWrite a specific title in 3 to 7 words, in the same language. Output only the title."
        ))]
        harness.maintenance = harness.naming = True
        try:
            async with asyncio.timeout(10):
                if not model:
                    available = await provider.list_models()
                    if not available:
                        return False
                    model = available[0].id
                value = await title_inside(conversation_id, provider, model)
                if not value:
                    value = await generate_title(messages, model)
            if not isinstance(value, str) or not value.strip():
                return False
            title = " ".join(value.split()).strip("`*\"'“”‘’# ").removesuffix(".")
            if not 1 <= len(title) <= 72:
                return False
            return store.save_automatic_title(conversation_id, first_id, title)
        except (AppError, TimeoutError):
            return False
        finally:
            harness.maintenance = harness.naming = False

    async def run_title(chat):
        return await summarize_title(chat, provider_for(store.provider()))

    learner = app.state.learner = learn.Learner(store, harness, provider_for, keeps)
    queue.others.append(learner.give_way)
    pilot = pilot_module.Pilot(store, harness, provider_for)
    speech.names = pilot.apps.spoken
    app.state.pilot = pilot
    if manager:
        manager.hold, manager.renewed = lambda: pilot.running, loaded
    pilot_module.routes(app, pilot, queue)
    artifacts.routes(app,store)
    knowledge.routes(app, store, storable)
    lab.routes(app, workspace, provider_for, queue)
    if tasks.enabled():
        tasks.routes(app, store, queue)
    transfer.routes(app, store, editable)
    images.routes(app, store)
    files.routes(app, store, speech)
    speech_module.routes(app, speech, parts)
    app.state.voice = speaker
    voice_module.routes(app, speaker)
    bring.routes(app, store, editable)
    memory.routes(app, store)
    cloud_module.routes(app, clouds, editable)
    connectors.routes(app, hub, editable)
    plugins.routes(app, shelf, editable)
    create.routes(app, studio, editable)
    starter_module.routes(app)
    vision.routes(app, manager, editable)
    own_engine.routes(app, manager, store, editable, loaded)

    @app.get("/api/work")
    async def work():
        return queue.list_recent()

    @app.get("/api/profile/days")
    def usage_days() -> list[UsageDay]:
        return store.daily_usage()

    @app.get("/api/profile/usage")
    def profile_usage() -> list[UsageWindow]:
        return store.profile_usage()

    @app.get("/api/network")
    async def network():
        from .network import events
        return list(reversed(events))

    @app.put("/api/network")
    async def change_network(update: NetworkChange) -> NetworkChange:
        editable()
        from . import network
        network.select(update.mode)
        return update

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "service": "workbench", "generation_active": harness.busy,
                "engine":manager.state if manager else "external"}

    @app.post("/api/provider/reconnect")
    async def reconnect():
        editable()
        if manager and manager.state=="failed":
            await manager.close()
            await manager.start(store)
        return {"ok":True}

    @app.get("/api/provider")
    async def provider_config() -> ProviderConfig:
        return store.provider()

    @app.put("/api/provider")
    async def save_provider(config: ProviderConfig) -> ProviderConfig:
        editable()
        if manager:
            await manager.close()
        clouds.leaving(store.provider(), config)
        store.configure_provider(config)
        if manager:
            await manager.start(store)
            loaded()
        return config

    @app.get("/api/provider/find")
    async def find_servers() -> list[FoundServer]:
        """Model servers that run on this PC at their usual address. Nothing outside this PC is asked."""
        async def look(name: str, port: int) -> FoundServer | None:
            address = f"http://127.0.0.1:{port}/v1"
            with suppress(AppError, httpx.HTTPError, ValueError, OSError):
                # Windows takes two seconds to say that nobody listens.
                async with asyncio.timeout(.6):
                    _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                async with asyncio.timeout(6):
                    health = {}
                    with suppress(AppError):
                        health = await LlamaProvider(app.state.inference, ProviderConfig(kind="openai", base_url=address))._tell("GET", "/health")
                    kind = "polystrata" if health.get("service") == "strata" else "openai"
                    models = await make_provider(app.state.inference, ProviderConfig(kind=kind, base_url=address)).list_models()
                    return FoundServer(name="PolyStrata" if kind == "polystrata" else name, kind=kind, base_url=address, models=len(models),
                                       tools=sum(model.capabilities.native_tools for model in models))
            return None
        return [found for found in await asyncio.gather(*(look(name, port) for name, port in SERVERS)) if found]

    @app.get("/api/provider/status")
    async def provider_status() -> ProviderStatus:
        try:
            return await get_provider_status(provider_for(store.provider()))
        except AppError as error:
            return ProviderStatus(online=False, detail=str(error))

    @app.put("/api/provider/context")
    async def engine_context(update: ContextChange) -> ContextChanged:
        editable()
        provider = provider_for(store.provider())
        own = runs_file(provider)
        if not own and not isinstance(provider, PolyStrataProvider):
            raise AppError("This provider manages its context window outside Core.", 422)
        harness.maintenance = True
        try:
            if manager and manager.state=="ready" and provider.base_url==manager.engine.url:
                await manager.change(update.tokens)
                provider=provider_for(store.provider())
            else:
                await provider.switch_context(update.tokens)
            settings = store.fit_context(manager.allocation) if own else store.save_engine_context(update.tokens, set(PROFILES.values()))
            return ContextChanged(provider=await get_provider_status(provider), settings=settings)
        finally:
            harness.maintenance = False

    @app.get("/api/tools")
    async def available_tools() -> list[ToolAvailability]:
        return [
            ToolAvailability(
                name=tool.name, display_name=tool.display_name, description=tool.description,
                permission=tool.permission, confirmation=tool.confirmation,
                unavailable=await tool.availability() if tool.availability else None,
            )
            for tool in registry.tools.values() if tool.name != DISCOVER.name
        ]

    @app.get("/api/settings")
    async def get_settings() -> Settings:
        return store.settings()

    @app.put("/api/settings")
    async def save_settings(settings: Settings) -> Settings:
        editable()
        settings = settings.inherit_tool_choices(store.settings())
        store.save_preference("settings", settings)
        return settings

    @app.post("/api/documents/word-text")
    async def word_text(request:Request):
        from .word_text import word_text, MAX_ARCHIVE
        payload=bytearray()
        async for chunk in request.stream():
            if len(payload)+len(chunk)>MAX_ARCHIVE:
                raise AppError("Choose a DOCX under 1.9 MB.",413)
            payload.extend(chunk)
        return await asyncio.to_thread(word_text,bytes(payload))

    @app.post("/api/history/search")
    def search_history(query:HistorySearch):
        return store.search_history(query.text, str(query.project) if query.project else None, query.archived)

    @app.get("/api/conversations")
    async def list_conversations() -> list[Conversation]:
        return store.conversations()

    @app.post("/api/conversations", status_code=201)
    async def create_conversation(project: UUID | None = None, new: NewConversation | None = None) -> ConversationDetail:
        new = new or NewConversation()
        folder = str(core_tools.working_folder(new.folder)) if new.folder else None
        return store.create(str(project) if project else None, kind=new.kind, folder=folder if new.kind == "core" else None, access=new.access)

    def core_chat(conversation_id: UUID) -> Conversation:
        chat = store.summary(str(conversation_id))
        if chat.kind != "core":
            raise AppError("This is not a Core chat.", 409)
        return chat

    @app.patch("/api/conversations/{conversation_id}/core")
    async def change_core(conversation_id: UUID, update: CoreChange) -> Conversation:
        editable()
        chat = core_chat(conversation_id)
        folder = str(core_tools.working_folder(update.folder)) if update.folder else None
        if folder and folder != chat.folder or update.access and update.access != chat.access:
            # What was allowed for the old setting does not carry over.
            harness.allowed.pop(chat.id, None)
        return store.change_core(chat.id, folder, update.access)

    @app.post("/api/conversations/{conversation_id}/compact")
    async def compact_core(conversation_id: UUID):
        editable()
        chat = core_chat(conversation_id)
        harness.maintenance = True
        try:
            return await core_agent.compact_now(harness, chat, provider_for(store.provider()))
        finally:
            harness.maintenance = False

    @app.post("/api/conversations/{conversation_id}/undo/{message_id}")
    async def undo_core(conversation_id: UUID, message_id: UUID):
        editable()
        return await asyncio.to_thread(core_agent.undo_changes, harness, core_chat(conversation_id), str(message_id))

    @app.get("/api/conversations/{conversation_id}")
    async def read_conversation(conversation_id: UUID) -> ConversationDetail:
        return store.conversation(str(conversation_id))

    @app.patch("/api/conversations/{conversation_id}")
    async def rename_conversation(conversation_id: UUID, update: ConversationTitle) -> Conversation:
        return store.rename(str(conversation_id), update.title)

    @app.post("/api/conversations/{conversation_id}/summarize-title")
    async def title_conversation(conversation_id: UUID):
        editable()
        return {"changed": await summarize_title(str(conversation_id), provider_for(store.provider()))}

    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    async def delete_conversation(conversation_id: UUID):
        editable()
        store.delete(str(conversation_id))
        await harness.programs.forget(str(conversation_id))

    @app.post("/api/conversations/{conversation_id}/generate")
    async def generate(conversation_id: UUID, action: Generate, request: Request):
        await queue.preempt()
        saved = store.settings()
        proposed = (action.settings or saved).inherit_tool_choices(saved)
        grants = tuple(p for p in proposed.tool_permissions if p in saved.tool_permissions and
                       ((p == "sandbox_python" and (action.allow_execution or action.ask_execution)) or p in ("mcp", "specialist", "web_read", "web_search")))
        action.settings = proposed.model_copy(update={"tool_permissions": grants})
        config = store.provider()
        provider = provider_for(config)
        job = await harness.start(str(conversation_id), action, provider, config, request.is_disconnected)
        # Legacy desktop clients decode a closed SSE event enum. The final message still carries tool records.
        live_tools = (request.headers.get("accept") != "text/event-stream" or
                      request.headers.get("x-barnum-tool-events") in ("1", "2"))

        async def events():
            aloud = voice_module.Reader(speaker) if action.spoken else None
            if aloud:
                speaker.muted = False
                await speaker.stop()
            try:
                started = GenerationEvent(
                    type="generation_started", generation_id=job.assistant.id,
                    context=job.assistant.context, messages=job.visible_messages,
                )
                yield f"data: {started.model_dump_json(exclude_none=True)}\n\n"
                while True:
                    try:
                        event = await asyncio.wait_for(job.events.get(), 10)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if aloud:
                        await aloud.event(event)
                    if event.type == "answer_reset" and request.headers.get("x-barnum-tool-events") != "2":
                        continue
                    if event.type in ("tool_update", "verification_update") and not live_tools:
                        continue
                    if event.type == "generation_finished" and event.message and event.message.settings:
                        context = event.message.context
                        policy = context.policy if context else None
                        tool = registry.tools.get(policy.local_tool) if policy else None
                        if tool and tool.title and policy.tool_mode in ("direct", "before_inference"):
                            source = store.title_source(str(conversation_id))
                            if source is not None:
                                store.save_automatic_title(str(conversation_id), source[0], tool.title)
                        else:
                            if getattr(provider, "summarize_title", None) and (source := store.title_source(str(conversation_id))):
                                queue.enqueue(str(conversation_id), source[0])
                    if event.type == "generation_finished" and saved.memory == "auto":
                        learner.note(str(conversation_id), harness.sent if harness.sent and harness.sent[0] == str(conversation_id) else None)
                    yield f"data: {event.model_dump_json(exclude_none=True)}\n\n"
                    if event.type in ("generation_finished", "generation_cancelled", "generation_error"):
                        return
            finally:
                job.stop()

        return StreamingResponse(events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.get("/api/approval")
    async def pending_approval():
        job = harness.job
        if job and job.pending and not job.cancel_requested:
            return {"generation":job.assistant.id,"key":job.pending[0]}
        return {}

    @app.post("/api/generations/{generation_id}/approval/{key}")
    async def approve(generation_id: UUID, key: UUID, allow: bool, remember: bool = False):
        job = harness.job
        if (not job or job.cancel_requested or job.assistant.id != str(generation_id)
                or not job.pending or job.pending[0] != key or job.pending[1].done()):
            raise AppError("This approval has expired.", 409)
        job.remember = allow and remember
        job.pending[1].set_result(allow)
        return {"accepted": True}

    @app.post("/api/generations/{generation_id}/cancel", status_code=202)
    async def cancel(generation_id: UUID):
        job = harness.job
        if job is None or job.assistant.id != str(generation_id):
            raise AppError("This generation is no longer active.", 404)
        job.stop()
        return {"status": "cancelling"}

    @app.post("/api/generations/{generation_id}/say", status_code=202)
    async def say(generation_id: UUID, words: Said):
        """A message for Core while it works."""
        job = harness.job
        if job is None or job.assistant.id != str(generation_id) or not job.hears or job.cancel_requested:
            raise AppError("Core has just finished. Send it as a new message.", 409)
        if len(job.said) >= 8:
            raise AppError("Core has not read your last messages yet.", 429)
        job.said.append(words.content.strip())
        return {"accepted": True}

    def core_folder(conversation_id) -> Path:
        chat = store.conversation(str(conversation_id))
        if chat.kind != "core" or not chat.folder:
            raise AppError("This chat has no folder.", 404)
        return core_tools.working_folder(chat.folder)

    @app.get("/api/conversations/{conversation_id}/programs")
    async def programs(conversation_id: UUID):
        found = harness.programs.chats.get(str(conversation_id))
        return found.listed(core_tools.without_keys) if found else []

    @app.post("/api/conversations/{conversation_id}/programs/{number}/stop")
    async def stop_program(conversation_id: UUID, number: int):
        await harness.programs.get(str(conversation_id), number).stop()
        return harness.programs.of(str(conversation_id)).listed(core_tools.without_keys)

    @app.get("/api/conversations/{conversation_id}/git")
    async def git_state(conversation_id: UUID):
        folder = core_folder(conversation_id)
        found = await core_git.later(core_git.status, folder)
        return found | {"branches": await core_git.later(core_git.branches, folder) if found["repository"] else []}

    @app.post("/api/conversations/{conversation_id}/git/diff")
    async def git_diff(conversation_id: UUID, wanted: GitFile):
        return await core_git.later(core_git.difference, core_folder(conversation_id), wanted.path)

    @app.post("/api/conversations/{conversation_id}/git/commit")
    async def git_commit(conversation_id: UUID, wanted: GitCommit):
        editable()
        return await core_git.later(core_git.commit, core_folder(conversation_id), wanted.message, wanted.paths)

    @app.post("/api/conversations/{conversation_id}/git/switch")
    async def git_switch(conversation_id: UUID, wanted: GitBranch):
        editable()
        folder = core_folder(conversation_id)
        found = await core_git.later(core_git.switch, folder, wanted.name, wanted.new)
        return found | {"branches": await core_git.later(core_git.branches, folder)}

    static = ROOT / "frontend/dist"
    if (static / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        async def frontend():
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
