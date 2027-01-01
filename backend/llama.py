"""Any local server with the usual chat endpoint: llama.cpp, Ollama, LM Studio and the like. Asks the server what its model can do."""
import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import aclosing, suppress
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

from .contracts import Capabilities, Model, PromptMessage, Settings
from .providers import OpenAIProvider, PolyStrataProvider, ProviderError, ProviderEvent, ReplayItem, ToolReasoning, usage_metrics
from .tool_registry import ToolCall, ToolOutput, ToolSpec


SMALLEST = 4096      # context to count on when a server does not tell. Ollama silently drops what does not fit
FRESH = 30.0         # seconds an answer about a model is good for


class LlamaProvider(OpenAIProvider):
    known = False      # whether this is llama.cpp, which takes a few fields more
    ponders = False    # whether the model of llama.cpp can think
    countless: set[str] = set()      # older llama.cpp servers that cannot count
    quiet: frozenset[str] = frozenset()      # models that Ollama can also run without thinking
    trusting = False   # Pilot tries a model also when nobody says that it can call tools
    extras: dict[str, dict] = {}     # what a service wants back with a call
    asked: dict[tuple[str, str], tuple[float, dict]] = {}
    silent: set[tuple[str, str]] = set()     # models whose server never tells the context

    @classmethod
    def of(cls, plain: OpenAIProvider):
        """The same connection for Pilot."""
        made = cls.__new__(cls)
        made.__dict__.update(plain.__dict__, pictures={}, trusting=True)
        return made

    async def _tell(self, method: str, path: str, body: dict | None = None) -> dict:
        """An answer from a page that only one kind of server has. LM Studio answers unknown pages with an error in a normal reply."""
        try:
            found = await self._json(method, self.origin + path, body, optional=True, timeout=3)
        except ProviderError:
            return {}
        return {} if found.get("error") else found

    async def _details(self, names: list[str]) -> dict[str, dict]:
        """For each model: context, tools and images, as far as the server knows them."""
        props = await self._tell("GET", "/props")
        if settings := props.get("default_generation_settings"):
            self.known = True
            able = props.get("chat_template_caps") or {}
            tools = able.get("supports_tools", able.get("supports_tool_calls"))
            if tools is None:
                tools = "tools" in (props.get("chat_template") or "")
            template = props.get("chat_template") or ""
            self.ponders = "think" in template or "reasoning" in template
            one = {"context": settings.get("n_ctx") if isinstance(settings, dict) else None, "tools": bool(tools),
                   "images": (props.get("modalities") or {}).get("vision") is True}
            return {name: one for name in names}
        self.known = False
        listed = (await self._tell("GET", "/api/v0/models")).get("data")
        if isinstance(listed, list):        # LM Studio
            return {item["id"]: {"context": item.get("loaded_context_length"), "tools": "tool_use" in (item.get("capabilities") or ()),
                                 "images": item.get("type") == "vlm", "chat": item.get("type") != "embeddings"}
                    for item in listed if isinstance(item, dict) and isinstance(item.get("id"), str)}
        if "version" not in await self._tell("GET", "/api/version"):
            return {}
        running = {item.get("name"): item.get("context_length") for item in (await self._tell("GET", "/api/ps")).get("models") or () if isinstance(item, dict)}

        async def show(name):
            key, now = (self.origin, name), monotonic()
            if key not in self.asked or now - self.asked[key][0] > FRESH:
                self.asked[key] = now, await self._tell("POST", "/api/show", {"model": name})
            able = self.asked[key][1].get("capabilities") or ()
            return name, {"context": running.get(name), "tools": "tools" in able, "images": "vision" in able, "chat": not able or "completion" in able}
        found = dict(await asyncio.gather(*(show(name) for name in names[:60])))
        self.quiet = frozenset(name for name in found if "thinking" in (self.asked[self.origin, name][1].get("capabilities") or ()))
        return found

    async def list_models(self) -> list[Model]:
        models = await super().list_models()
        details = await self._details([model.id for model in models])
        result = []
        for model in models:
            about = details.get(model.id, {})
            if about.get("chat") is False:
                continue        # it only makes embeddings
            context = about.get("context")
            extras = dict.fromkeys(("top_k", "min_p", "repetition_penalty", "presence_penalty", "frequency_penalty", "seed", "native_prompt_count"), self.known)
            able = Capabilities(**extras, reasoning_budget=self.known and self.ponders, reasoning=("default", "instant", "low") if self.known else ("default", "instant") if model.id in self.quiet else ("default",),
                                native_tools=self.trusting or bool(about.get("tools")), images=bool(about.get("images")))
            result.append(model.model_copy(update={"context": context if type(context) is int and context > 0 else model.context, "capabilities": able}))
        # Core begins with the first one: better one that is loaded already, and one that can use tools, than a large one that happens to be listed first.
        return sorted(result, key=lambda model: (not (details.get(model.id, {}).get("context") and not self.known), not model.capabilities.native_tools)) if details else result

    async def context_of(self, model: str) -> int:
        """The context of a model that is not loaded yet. Ollama and LM Studio know it only after loading, so a tiny request does that."""
        if (self.origin, model) in self.silent:
            return SMALLEST
        with suppress(ProviderError):
            await self._json("POST", self.base_url + "/chat/completions",
                             {"model": model, "messages": [{"role": "user", "content": "Hi"}], "max_tokens": 1, "stream": False}, timeout=300)
        with suppress(ProviderError):
            for found in await self.list_models():
                if found.id == model and found.context:
                    return found.context
        self.silent.add((self.origin, model))
        return SMALLEST

    def generation_parameters(self, settings: Settings) -> dict:
        """llama.cpp also takes the finer controls. Other servers may refuse a field that they do not know."""
        return {"max_tokens": settings.max_tokens, **PolyStrataProvider.sampling(settings)} if self.known else super().generation_parameters(settings)

    @staticmethod
    def described(tools) -> list[dict]:
        return [{"type": "function", "function": {"name": tool.name, "description": tool.description, "parameters": tool.parameters}} for tool in tools]

    async def count_prompt(self, messages, settings) -> int | None:
        return await self.count_with_tools(messages, settings, ())

    async def count_with_tools(self, messages, settings, tools) -> int | None:
        """The exact size, from llama.cpp. Pictures are left out here, as Core counts them itself."""
        if not self.known or self.origin in self.countless:
            return None
        body = {"model": settings.model, "messages": self.messages(messages, pictures=False),
                "chat_template_kwargs": {"enable_thinking": settings.reasoning != "instant"}}
        if tools:
            body["tools"] = self.described(tools)
        try:
            found = await self._json("POST", self.base_url + "/chat/completions/input_tokens", body, optional=True)
        except ProviderError:
            return None
        if not found:
            self.countless.add(self.origin)
        count = found.get("input_tokens")
        return count if type(count) is int and count > 0 else None

    async def stream(self, messages: list[PromptMessage], settings: Settings) -> AsyncIterator[ProviderEvent]:
        """Without tools, but with pictures and thoughts under both of their names."""
        async with aclosing(self.stream_with_tools(messages, settings, (), allow_calls=False)) as events:
            async for event in events:
                yield event

    def messages(self, items: list[ReplayItem], pictures: bool = True) -> list[dict]:
        """Thoughts, words and calls of one answer belong into one message."""
        out: list[dict] = []
        for item in items:
            if isinstance(item, ToolOutput):
                out.append({"role": "tool", "tool_call_id": item.call_id, "content": item.output})
                continue
            if isinstance(item, PromptMessage) and item.role != "assistant":
                shown = [self.pictures[image.id] for image in item.images if pictures and image.id in self.pictures]
                out.append({"role": item.role, "content": [*({"type": "image_url", "image_url": {"url": url}} for url in shown),
                                                           {"type": "text", "text": item.content}] if shown else item.content})
                continue
            if not out or out[-1]["role"] != "assistant":
                out.append({"role": "assistant", "content": ""})
            last = out[-1]
            if isinstance(item, ToolReasoning):
                last["reasoning_content"] = last.get("reasoning_content", "") + item.text
            elif isinstance(item, ToolCall):
                last.setdefault("tool_calls", []).append(
                    {"id": item.call_id, "type": "function", "function": {"name": item.name, "arguments": item.arguments}})
            else:
                last["content"] += item.content
        return out

    async def stream_with_tools(self, items: list[ReplayItem], settings: Settings, tools: tuple[ToolSpec, ...],
                                *, allow_calls: bool, required_tool: str | None = None) -> AsyncIterator[ProviderEvent]:
        body = {"model": settings.model, "messages": self.messages(items), "stream": True, "stream_options": {"include_usage": True},
                **self.generation_parameters(settings)}
        if self.known:
            body.update(cache_prompt=True, chat_template_kwargs={"enable_thinking": settings.reasoning != "instant"})
        if self.known and settings.reasoning != "instant" and settings.reasoning_budget_tokens is not None:
            body["thinking_budget_tokens"] = settings.reasoning_budget_tokens
        if settings.model in self.quiet and settings.reasoning == "instant":
            body["reasoning_effort"] = "none"
        if tools:
            body["tools"] = self.described(tools)
            body["tool_choice"] = "auto" if allow_calls else "none"
        thought, said, calls, finish = "", "", {}, None
        async for packet in self._events("/chat/completions", body):
            if packet.get("error"):
                raise ProviderError("The model ended with an error.", 502)
            if metrics := usage_metrics(packet.get("usage") or {}, packet.get("timings") or {}):
                yield ProviderEvent("metrics", metrics=metrics)
            for choice in (packet.get("choices") or [])[:1]:
                delta = choice.get("delta") or {}
                if isinstance(part := delta.get("reasoning_content") or delta.get("reasoning"), str) and part:
                    thought += part
                    yield ProviderEvent("reasoning", text=part)
                if isinstance(part := delta.get("content"), str) and part:
                    said += part
                    yield ProviderEvent("answer", text=part)
                for part in delta.get("tool_calls") or []:
                    call = calls.setdefault(part.get("index", 0), {"call_id": "", "name": "", "arguments": ""})
                    function = part.get("function") or {}
                    call["call_id"] = part.get("id") or call["call_id"]
                    call["name"] += function.get("name") or ""
                    call["arguments"] += function.get("arguments") or ""
                    if isinstance(part.get("extra_content"), dict) and call["call_id"]:
                        if len(self.extras) > 2000:
                            self.extras.clear()
                        self.extras[call["call_id"]] = part["extra_content"]
                finish = choice.get("finish_reason") or finish
        if not finish:
            raise ProviderError("The model stopped before its answer was complete.", 502)
        replay = []
        if calls and finish != "length":
            try:
                done = [ToolCall.model_validate({**call, "call_id": call["call_id"] or f"call_{uuid4().hex}"}) for _, call in sorted(calls.items())]
                for call in done:
                    json.loads(call.arguments)
            except (ValidationError, ValueError):
                raise ProviderError("The model sent an invalid tool call.", 502) from None
            replay = [*([ToolReasoning(thought)] if thought else []), *([PromptMessage(role="assistant", content=said)] if said.strip() else []), *done]
        yield ProviderEvent("finished", finish_reason=finish, replay=tuple(replay))
