import json
import re
from collections.abc import AsyncIterator
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Literal, Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import ValidationError

from .contracts import AppError, Capabilities, Metric, Metrics, Model, PromptMessage, ProviderConfig, Settings
from .engine_profiles import SUPPORTED_PROFILES as PROFILES
from .tool_registry import ToolCall, ToolDelta, ToolOutput, ToolSpec


class ProviderError(AppError):
    pass


@dataclass(frozen=True)
class ToolReasoning:
    text: str
    raw: dict | None = None      # what a service on the internet wants back unchanged


ReplayItem = PromptMessage | ToolReasoning | ToolCall | ToolOutput


@dataclass(frozen=True)
class ProviderEvent:
    type: Literal["reasoning", "answer", "tool_delta", "metrics", "finished"]
    text: str | None = None
    metrics: Metrics = field(default_factory=dict)
    finish_reason: str | None = None
    replay: tuple[ReplayItem, ...] = ()
    tool_delta: ToolDelta | None = None


class InferenceProvider(Protocol):
    def generation_parameters(self, settings: Settings) -> dict: ...
    async def list_models(self) -> list[Model]: ...
    async def count_prompt(self, messages: list[PromptMessage], settings: Settings) -> int | None: ...
    def stream(self, messages: list[PromptMessage], settings: Settings) -> AsyncIterator[ProviderEvent]: ...
    async def hardware_sample(self) -> Metrics: ...
    async def count_with_tools(self, messages: list[PromptMessage], settings: Settings,
                               tools: tuple[ToolSpec, ...]) -> int | None: ...
    def stream_with_tools(self, items: list[ReplayItem], settings: Settings, tools: tuple[ToolSpec, ...],
                          *, allow_calls: bool, required_tool: str | None = None) -> AsyncIterator[ProviderEvent]: ...


def _provider_http_error(status: int) -> ProviderError:
    if status == 409:
        return ProviderError("The inference server is busy. Try again once the current request finishes.", 409)
    if status in (401, 403):
        return ProviderError("The inference provider requires valid credentials.", 502)
    if status in (408, 504):
        return ProviderError("The inference provider timed out.", 504)
    if status in (429, 503):
        return ProviderError("The inference provider is busy or unavailable. Try again shortly.", 503)
    if status == 404:
        return ProviderError("The inference endpoint or model was not found. Check the provider settings.", 502)
    if status in (400, 422):
        return ProviderError("The inference provider rejected the request. Check the model, settings and context.", 422)
    return ProviderError(f"The inference provider returned HTTP {status}.", 502)


def _transport_error(error: httpx.RequestError) -> ProviderError:
    if isinstance(error, httpx.TimeoutException):
        return ProviderError("The inference provider timed out. Check that it is running and responding.", 504)
    if isinstance(error, httpx.ConnectError):
        return ProviderError("Core cannot reach the model server. Start it, or check its address in Settings under Models.", 503)
    return ProviderError("The connection to the inference provider was interrupted.", 502)


def _number(value, *, positive: bool = False):
    if type(value) is int and 0 <= value < 2**53 and (value > 0 or not positive):
        return value
    if type(value) is float and 0 <= value < 2**53 and (value > 0 or not positive):
        return value
    return None


def _record(target: Metrics, values: dict, fields: dict[str, str], *, sample: bool = False):
    if not isinstance(values, dict):
        return
    for source_key, dest_key in fields.items():
        value = _number(values.get(source_key))
        if value is not None:
            target[dest_key] = Metric(value=value, source="backend_sample" if sample else "backend")


def usage_metrics(usage: dict, timings: dict) -> Metrics:
    if not isinstance(usage, dict):
        usage = {}
    metrics: Metrics = {}
    _record(metrics, usage, {
        "input_tokens": "input_tokens", "prompt_tokens": "input_tokens",
        "output_tokens": "output_tokens", "completion_tokens": "output_tokens",
    })
    input_details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
    output_details = usage.get("output_tokens_details") or usage.get("completion_tokens_details") or {}
    _record(metrics, input_details, {"cached_tokens": "cached_tokens"})
    _record(metrics, output_details, {"reasoning_tokens": "reasoning_tokens", "answer_tokens": "answer_tokens",
                                      "tool_call_tokens": "tool_call_tokens"})
    _record(metrics, timings, {
        "prompt_per_second": "prefill_tokens_per_second", "predicted_per_second": "decode_tokens_per_second",
        "prompt_ms": "prefill_ms", "predicted_ms": "decode_ms",
        "draft_n": "draft_tokens", "draft_n_accepted": "accepted_draft_tokens",
    })
    for subset, total in (("cached_tokens", "input_tokens"), ("reasoning_tokens", "output_tokens"),
                          ("answer_tokens", "output_tokens"), ("accepted_draft_tokens", "draft_tokens")):
        if subset in metrics and total in metrics and metrics[subset].value > metrics[total].value:
            del metrics[subset]
    if metrics.get("draft_tokens") and metrics["draft_tokens"].value > 0 and "accepted_draft_tokens" in metrics:
        metrics["draft_acceptance_percent"] = Metric(
            value=round(100 * metrics["accepted_draft_tokens"].value / metrics["draft_tokens"].value, 2), source="derived",
        )
    return metrics


async def sse_data(source: AsyncIterator[str]) -> AsyncIterator[dict]:
    lines: list[str] = []
    size = 0
    async for line in source:
        if line.startswith("data:"):
            size += len(line)
            if size > 8 * 1024 * 1024:
                raise ProviderError("The provider sent an oversized streaming event.", 502)
            lines.append(line.removeprefix("data:").removeprefix(" "))
        elif not line and lines:
            raw = "\n".join(lines)
            lines.clear()
            size = 0
            if raw == "[DONE]":
                return
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                raise ProviderError("The provider sent invalid streaming data.", 502) from None
            if not isinstance(data, dict):
                raise ProviderError("The provider sent an unexpected streaming event.", 502)
            yield data
    if lines:
        raise ProviderError("The provider stream ended mid-event.", 502)


class NoStream(Exception):
    """The answer is something else than a stream. Holds its beginning."""


async def stream_lines(response: httpx.Response) -> AsyncIterator[str]:
    """The lines of an event stream. Some services send one without saying so in the header, so the content decides."""
    named, begun, other, size = "text/event-stream" in response.headers.get("content-type", ""), False, [], 0
    async for line in response.aiter_lines():
        if named or begun:
            yield line
        elif not other and re.match(r"\ufeff?(?:data|event|id|retry)?:", line):
            begun = True
            yield line.removeprefix("\ufeff")
        elif line.strip():
            other.append(line)
            size += len(line)
            if size > 100_000:
                break
    if not named and not begun:
        raise NoStream("\n".join(other))


class OpenAIProvider:
    def __init__(self, client: httpx.AsyncClient, config: ProviderConfig, key: str = ""):
        self.client = client
        self.base_url = config.base_url
        url = urlsplit(config.base_url)
        if url.hostname == "localhost":
            url = url._replace(netloc="127.0.0.1" + (f":{url.port}" if url.port else ""))
            self.base_url = url.geturl()
        self.origin = urlunsplit((url.scheme, url.netloc, "", "", ""))
        self.pictures: dict[str, str] = {}
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}
        # Holds a request while Core renews its own engine. Other servers have none.
        self.turn = lambda writes: nullcontext()

    def failure(self, status: int, raw: bytes = b"") -> ProviderError:
        return _provider_http_error(status)

    def unstreamed(self, said: str, kind: str) -> ProviderError:
        """The request was accepted, but no stream came back."""
        try:
            body = json.loads(said)
        except ValueError:
            body = None
        if isinstance(body, dict) and (body.get("error") or body.get("detail")):
            return self.failure(400, said.encode())
        sent = kind.split(";")[0][:60] or "something without a type" if said else "nothing"
        return ProviderError(f"The model service accepted the request but did not stream an answer. It sent {sent}.", 502)

    async def ready(self):
        """Runs before every request."""

    async def _json(self, method: str, url: str, body: dict | None = None, *, optional: bool = False,
                    timeout: float = 10) -> dict:
        await self.ready()
        try:
            async with self.turn(method == "POST"):
                response = await self.client.request(
                    method, url, json=body, headers=self.headers, timeout=httpx.Timeout(timeout, connect=3)
                )
        except httpx.RequestError as error:
            raise _transport_error(error) from error
        if response.status_code != 200:
            if optional and response.status_code in (404, 405, 501):
                return {}
            raise self.failure(response.status_code, response.content)
        try:
            data = response.json()
        except ValueError:
            raise ProviderError("The inference endpoint did not return JSON.", 502) from None
        if not isinstance(data, dict):
            raise ProviderError("The inference endpoint returned an unexpected response.", 502)
        return data

    def _capabilities(self, model_id: str, metadata: dict | None = None) -> Capabilities:
        return Capabilities()

    async def list_models(self) -> list[Model]:
        result = await self._json("GET", self.base_url + "/models")
        models = result.get("data")
        if not isinstance(models, list):
            raise ProviderError("The endpoint did not return an OpenAI-compatible model list.", 502)
        discovered = {}
        for item in models:
            if not isinstance(item, dict):
                continue
            model_id = item.get("id")
            if not isinstance(model_id, str) or not 1 <= len(model_id) <= 250:
                continue
            context = next(
                (item[key] for key in ("max_model_len", "context_length", "max_context_length")
                 if type(item.get(key)) is int and item[key] > 0), None
            )
            discovered[model_id] = Model(id=model_id, context=context, capabilities=self._capabilities(model_id, item))
        return list(discovered.values())

    async def count_prompt(self, messages: list[PromptMessage], settings: Settings) -> int | None:
        return None

    async def hardware_sample(self) -> Metrics:
        return {}

    async def summarize_title(self, messages: list[PromptMessage], model: str) -> str | None:
        result = await self._json("POST", self.base_url + "/chat/completions", {
            "model": model, "messages": [message.model_dump(exclude={"images"}) for message in messages],
            "stream": False, "temperature": 0.2, "max_tokens": 32,
        })
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return None
        message = choices[0].get("message")
        return message.get("content") if isinstance(message, dict) else None

    @staticmethod
    def sampling(settings: Settings) -> dict:
        if settings.provider_sampling_defaults:
            return {}
        return {"temperature": settings.temperature, "top_p": settings.top_p}

    def generation_parameters(self, settings: Settings) -> dict:
        return {"max_tokens": settings.max_tokens, **self.sampling(settings)}

    async def _events(self, path: str, body: dict) -> AsyncIterator[dict]:
        await self.ready()
        try:
            async with self.turn(True), self.client.stream(
                "POST", self.base_url + path, json=body, headers=self.headers
            ) as response:
                # Older compatible servers implement streaming but reject the optional usage flag.
                if response.status_code in (400, 422) and "stream_options" in body:
                    raw = await response.aread()
                    if b"stream_options" in raw.lower() or b"include_usage" in raw.lower():
                        fallback = {key: value for key, value in body.items() if key != "stream_options"}
                    else:
                        raise self.failure(response.status_code, raw)
                else:
                    if response.status_code != 200:
                        raise self.failure(response.status_code, await response.aread())
                    try:
                        async for event in sse_data(stream_lines(response)):
                            yield event
                    except NoStream as other:
                        raise self.unstreamed(str(other), response.headers.get("content-type", "")) from None
                    return
            async for event in self._events(path, fallback):
                yield event
        except httpx.RequestError as error:
            failure = _transport_error(error)
            # The connection dropped. Asking again can help, unlike after an answer the engine refused or garbled.
            failure.transient = not isinstance(error, httpx.TimeoutException)
            raise failure from error

    async def stream(self, messages: list[PromptMessage], settings: Settings) -> AsyncIterator[ProviderEvent]:
        body = {
            "model": settings.model, "messages": [message.model_dump(exclude={"images"}) for message in messages],
            "stream": True, "stream_options": {"include_usage": True}, **self.generation_parameters(settings),
        }
        finish = None
        async for packet in self._events("/chat/completions", body):
            if packet.get("error"):
                raise ProviderError("The provider ended generation with an error.", 502)
            metrics = usage_metrics(packet.get("usage") or {}, packet.get("timings") or {})
            if metrics:
                yield ProviderEvent("metrics", metrics=metrics)
            choices = packet.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}
            for field_name, event_type in (("reasoning_content", "reasoning"), ("content", "answer")):
                part = delta.get(field_name)
                if isinstance(part, str) and part:
                    yield ProviderEvent(event_type, text=part)
            finish = choice.get("finish_reason") or finish
        if not finish:
            raise ProviderError("The provider stream ended before reporting completion.", 502)
        yield ProviderEvent("finished", finish_reason=finish)


async def sized(provider: InferenceProvider, model: Model, settings: Settings) -> Model:
    """The model with a context size, also when the server tells it only after loading the model or never."""
    if model.context or settings.context_window or not hasattr(provider, "context_of"):
        return model
    return model.model_copy(update={"context": await provider.context_of(model.id)})


class MessagesProvider(OpenAIProvider):
    """Local Messages-compatible endpoints with /models discovery, text only."""
    def __init__(self, client, config, key=""):
        super().__init__(client, config)
        self.headers = {"anthropic-version": "2023-06-01"}
        if key:
            self.headers["x-api-key"] = key

    def generation_parameters(self, settings):
        return {"max_tokens": settings.max_tokens, **(
            {} if settings.provider_sampling_defaults else {"temperature": min(1, settings.temperature)}
        )}

    @staticmethod
    def body(messages, model, **params):
        body = {"model": model, **params, "messages": [
            {"role": m.role, "content": m.content} for m in messages if m.role != "system"
        ]}
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        if system:
            body["system"] = system
        return body

    async def summarize_title(self, messages, model):
        result = await self._json("POST", self.base_url + "/messages",
                                  self.body(messages, model, max_tokens=32, temperature=0.2))
        for block in result.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                return block["text"]
        return None

    async def stream(self, messages, settings):
        body = self.body(messages, settings.model, stream=True, **self.generation_parameters(settings))
        reason = None
        async for packet in self._events("/messages", body):
            kind = packet.get("type")
            delta = packet.get("delta") or {}
            if not isinstance(delta, dict) or kind == "error":
                raise ProviderError("Messages endpoint returned an invalid event or error.", 502)
            if kind == "message_start" and isinstance(packet.get("message"), dict):
                metrics = usage_metrics(packet["message"].get("usage"), {})
                metrics.pop("output_tokens", None)
                if metrics:
                    yield ProviderEvent("metrics", metrics=metrics)
            elif kind == "content_block_delta":
                if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                    yield ProviderEvent("answer", text=delta["text"])
                elif delta.get("type") == "thinking_delta" and isinstance(delta.get("thinking"), str):
                    yield ProviderEvent("reasoning", text=delta["thinking"])
            elif kind == "message_delta":
                reason = delta.get("stop_reason") or reason
                metrics = usage_metrics(packet.get("usage"), {})
                if metrics:
                    yield ProviderEvent("metrics", metrics=metrics)
            elif kind == "message_stop" and reason in ("end_turn", "max_tokens", "stop_sequence"):
                yield ProviderEvent("finished", finish_reason="length" if reason == "max_tokens" else "stop")
                return
        raise ProviderError("Incomplete or unsupported Messages response.", 502)


class PolyStrataProvider(OpenAIProvider):
    sees_images = False

    async def context_options(self) -> tuple[int | None, list[int]]:
        if self.base_url != "http://127.0.0.1:8080/v1":
            return None, []
        registry = await self._json("GET", self.origin + "/api/models", optional=True)
        entries = registry.get("models")
        if not isinstance(entries, list):
            return None, []
        ready = {entry["context"]: entry for entry in entries if isinstance(entry, dict)
                 and type(entry.get("context")) is int and entry["context"] in PROFILES
                 and entry.get("id") == PROFILES[entry["context"]]
                 and entry.get("status") not in ("unavailable", "loading")}
        current = next((tokens for tokens, entry in ready.items() if entry.get("current") is True), None)
        return current, sorted(ready) if current is not None and len(ready) > 1 else []

    async def switch_context(self, tokens: int):
        _, choices = await self.context_options()
        if tokens not in choices:
            raise ProviderError("That engine context is unavailable in the installed PolyStrata profiles.", 422)
        # Sending the active profile also loads it if someone unloaded it in the Monitor.
        await self._json("POST", self.origin + "/api/models/load", {"model": PROFILES[tokens]}, timeout=165)
        health = await self._json("GET", self.origin + "/health")
        if not health.get("loaded") or health.get("max_context") != tokens or health.get("model") != PROFILES[tokens]:
            raise ProviderError(f"PolyStrata did not report the requested {tokens:,}-token context.", 502)

    async def summarize_title(self, messages: list[PromptMessage], model: str) -> str | None:
        options = Settings(model=model, reasoning="instant", temperature=0.2, max_tokens=48)
        result = await self._json("POST", self.base_url + "/responses", {
            "model": model, "input": [item.model_dump(exclude={"images"}) for item in messages], "store": False,
            "stream": False, **self.generation_parameters(options),
            "text": {"format": {"type": "json_schema", "name": "chat_title", "strict": True,
                                "schema": {"type": "object", "properties": {"title": {"type": "string"}},
                                           "required": ["title"], "additionalProperties": False}}},
        })
        output = result.get("output")
        if result.get("status") != "completed" or not isinstance(output, list):
            return None
        text = "".join(part["text"] for item in output if isinstance(item, dict) and item.get("type") == "message"
                       for part in (item.get("content") if isinstance(item.get("content"), list) else [])
                       if isinstance(part, dict) and isinstance(part.get("text"), str))
        try:
            value = json.loads(text)
        except ValueError:
            return None
        return value.get("title") if isinstance(value, dict) and isinstance(value.get("title"), str) else None

    def _capabilities(self, model_id: str, metadata: dict | None = None) -> Capabilities:
        qwen4 = "qwen4" in model_id.lower()
        reported = (metadata or {}).get("supported_reasoning_efforts")
        if isinstance(reported, list):
            reasoning = ("default", *(mode for mode, wire in (("instant", "none"), ("low", "low"),
                         ("high", "high"), ("xhigh", "xhigh")) if wire in reported))
        else:
            reasoning = ("default", "instant", "low", "high", "xhigh") if qwen4 else ("default",)
        return Capabilities(
            top_k=True, min_p=True, repetition_penalty=True, seed=True,
            presence_penalty=qwen4, frequency_penalty=qwen4,
            reasoning=reasoning,
            native_prompt_count=True, reasoning_budget=qwen4, native_tools=qwen4,
            tool_transport="responses" if qwen4 else None, named_tool_choice=qwen4, images=self.sees_images,
        )

    async def list_models(self) -> list[Model]:
        health = await self._json("GET", self.origin + "/health")
        if health.get("service") != "strata":
            raise ProviderError("This server is not PolyStrata. In Settings under Models, choose “Ollama, LM Studio, other”.", 502)
        self.sees_images = health.get("images") is True
        models = await super().list_models()
        allocated = health.get("max_context")
        if type(allocated) is not int or allocated < 1:
            return models
        return [model.model_copy(update={"context": allocated}) if model.id == health.get("model") else model
                for model in models]

    async def count_prompt(self, messages: list[PromptMessage], settings: Settings) -> int | None:
        return await self.count_with_tools(messages, settings, ())

    async def count_with_tools(self, messages: list[PromptMessage], settings: Settings,
                               tools: tuple[ToolSpec, ...]) -> int | None:
        body = {
            "model": settings.model,
            "messages": [self._counted(item) for item in messages if getattr(item, "role", None) != "system"],
            "system": "\n\n".join(item.content for item in messages if getattr(item, "role", None) == "system"),
        }
        # The count endpoint uses the Anthropic request template. The chat request uses Responses.
        # The harness treats this count as a preflight estimate and reserves room for template differences.
        if settings.reasoning != "default":
            body["thinking"] = {"type": "disabled"} if settings.reasoning == "instant" else {"type": "adaptive"}
        if tools:
            body["tools"] = [
                {"name": tool.name, "description": tool.description, "input_schema": tool.parameters}
                for tool in tools
            ]
        result = await self._json("POST", self.base_url + "/messages/count_tokens", body, optional=True)
        if not result:
            return None
        value = result.get("input_tokens")
        if type(value) is not int or value < 0:
            raise ProviderError("PolyStrata returned an invalid prompt token count.", 502)
        return value

    @staticmethod
    def sampling(settings: Settings) -> dict:
        values = OpenAIProvider.sampling(settings)
        for field_name in ("top_k", "min_p", "repetition_penalty", "presence_penalty", "frequency_penalty", "seed"):
            value = getattr(settings, field_name)
            if value is not None:
                values[field_name] = value
        return values

    async def hardware_sample(self) -> Metrics:
        data = await self._json("GET", self.origin + "/metrics")
        metrics: Metrics = {}
        _record(metrics, data.get("hardware") or {}, {
            "gpu_mem_used": "vram_used_bytes", "gpu_mem_total": "vram_total_bytes",
        }, sample=True)
        return metrics

    def generation_parameters(self, settings: Settings) -> dict:
        options = {"max_output_tokens": settings.max_tokens, **self.sampling(settings)}
        if settings.reasoning != "default":
            options["reasoning"] = {"effort": "none" if settings.reasoning == "instant" else settings.reasoning}
        if settings.reasoning_budget_tokens is not None:
            options["reasoning_budget_tokens"] = settings.reasoning_budget_tokens
        return options

    @staticmethod
    def _counted(item: ReplayItem) -> dict:
        if isinstance(item, ToolCall):
            return {"role": "assistant", "content": [
                {"type": "tool_use", "id": item.call_id, "name": item.name, "input": json.loads(item.arguments)}]}
        if isinstance(item, ToolOutput):
            return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": item.call_id, "content": item.output}]}
        return item.model_dump(exclude={"images"})

    def _input_item(self, item: ReplayItem) -> dict:
        if isinstance(item, ToolReasoning):
            return {"type": "reasoning", "summary": [],
                    "content": [{"type": "reasoning_text", "text": item.text}]}
        if isinstance(item, ToolCall):
            return {"type": "function_call", **item.model_dump()}
        if isinstance(item, ToolOutput):
            return {"type": "function_call_output", **item.model_dump()}
        shown = [self.pictures[image.id] for image in item.images if image.id in self.pictures]
        if not shown:
            return item.model_dump(exclude={"images"})
        return {"role": item.role, "content": [*({"type": "input_image", "image_url": url} for url in shown),
                                               {"type": "input_text", "text": item.content}]}

    @staticmethod
    def _replay(items: list) -> tuple[ReplayItem, ...]:
        replay = []
        calls = set()
        if not isinstance(items, list):
            raise ProviderError("PolyStrata returned an invalid tool response.", 502)
        for item in items:
            if not isinstance(item, dict):
                raise ProviderError("PolyStrata returned an invalid output item.", 502)
            kind = item.get("type")
            if kind == "function_call":
                if item.get("status") != "completed":
                    raise ProviderError("PolyStrata ended with a partial tool request.", 502)
                try:
                    call = ToolCall.model_validate({
                        key: item.get(key) for key in ("name", "arguments", "call_id")
                    }, strict=True)
                except ValidationError:
                    raise ProviderError("PolyStrata returned an invalid tool request.", 502) from None
                if call.call_id in calls:
                    raise ProviderError("PolyStrata repeated a tool call ID.", 502)
                calls.add(call.call_id)
                replay.append(call)
            elif kind in ("reasoning", "message"):
                expected = "reasoning_text" if kind == "reasoning" else "output_text"
                parts = item.get("content")
                if not isinstance(parts, list):
                    raise ProviderError("PolyStrata returned invalid replay content.", 502)
                content = "".join(part["text"] for part in parts if isinstance(part, dict) and
                                  part.get("type") == expected and isinstance(part.get("text"), str))
                if content:
                    replay.append(ToolReasoning(content) if kind == "reasoning" else
                                  PromptMessage(role="assistant", content=content))
            else:
                raise ProviderError("PolyStrata returned an unsupported output item.", 502)
        return tuple(replay) if calls else ()

    def stream(self, messages: list[PromptMessage], settings: Settings) -> AsyncIterator[ProviderEvent]:
        return self.stream_with_tools(list(messages), settings, (), allow_calls=False)

    async def stream_with_tools(self, items: list[ReplayItem], settings: Settings, tools: tuple[ToolSpec, ...],
                                *, allow_calls: bool, required_tool: str | None = None) -> AsyncIterator[ProviderEvent]:
        body = {
            "model": settings.model, "input": [self._input_item(item) for item in items],
            "stream": True, "store": False, **self.generation_parameters(settings),
        }
        if tools and allow_calls:
            body.update(
                tools=[{"type": "function", "name": tool.name, "description": tool.description,
                        "parameters": tool.parameters} for tool in tools],
                tool_choice={"type": "function", "name": required_tool} if required_tool else "auto",
                parallel_tool_calls=not required_tool,
            )
        elif tools:
            body["tool_choice"] = "none"
        saw_text = False
        async for packet in self._events("/responses", body):
            kind = packet.get("type")
            if kind in ("error", "response.failed"):
                raise ProviderError("PolyStrata ended generation with an error.", 502)
            if kind in ("response.reasoning_text.delta", "response.output_text.delta"):
                part = packet.get("delta")
                if isinstance(part, str) and part:
                    saw_text |= kind == "response.output_text.delta" and bool(part.strip())
                    yield ProviderEvent("reasoning" if kind == "response.reasoning_text.delta" else "answer", text=part)
            if kind == "response.function_call_arguments.delta" and isinstance(packet.get("delta"), str):
                yield ProviderEvent("tool_delta", tool_delta=ToolDelta(
                    index=packet.get("output_index") if type(packet.get("output_index")) is int else None,
                    item_id=packet.get("item_id") if isinstance(packet.get("item_id"), str) else None,
                    arguments=packet["delta"],
                ))
            if kind in ("response.completed", "response.incomplete"):
                response = packet.get("response") or {}
                if not isinstance(response, dict):
                    raise ProviderError("PolyStrata returned an invalid completion event.", 502)
                metrics = usage_metrics(response.get("usage") or {}, packet.get("timings") or {})
                if metrics:
                    yield ProviderEvent("metrics", metrics=metrics)
                detail = response.get("incomplete_details") or {}
                if not isinstance(detail, dict):
                    raise ProviderError("PolyStrata returned an invalid stop reason.", 502)
                reason = detail.get("reason") or ("incomplete" if kind == "response.incomplete" else "stop")
                items = response.get("output") or []
                replay = ()
                if reason == "stop":
                    # Some compatible streams deliver final text only on the terminal
                    # message. Never turn reasoning or function arguments into text.
                    if not saw_text and isinstance(items, list):
                        for item in items:
                            if (not isinstance(item, dict) or item.get("type") != "message"
                                    or item.get("role", "assistant") != "assistant"
                                    or item.get("status", "completed") != "completed"
                                    or not isinstance(item.get("content"), list)):
                                continue
                            for part in item["content"]:
                                if (isinstance(part, dict) and part.get("type") == "output_text"
                                        and isinstance(part.get("text"), str) and part["text"].strip()):
                                    yield ProviderEvent("answer", text=part["text"])
                    if allow_calls:
                        replay = self._replay(items)
                        if replay:
                            reason = "tool_calls"
                    elif isinstance(items, list) and any(isinstance(item, dict) and
                                                         item.get("type") == "function_call" for item in items):
                        reason = "unexpected_tool_call"
                yield ProviderEvent("finished", replay=replay,
                                    finish_reason="length" if reason == "max_output_tokens" else reason)
                return
        raise ProviderError("The PolyStrata stream ended before reporting completion.", 502)


def make_provider(client: httpx.AsyncClient, config: ProviderConfig, key: str = "") -> InferenceProvider:
    from .llama import LlamaProvider
    implementation = {"polystrata": PolyStrataProvider, "openai": LlamaProvider, "anthropic": MessagesProvider}[config.kind]
    return implementation(client, config, key)
