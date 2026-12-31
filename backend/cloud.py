"""Models on the internet, for people who choose one: a ChatGPT plan, or an API key of a service.

Nothing here runs by itself. While such a model is chosen, chats, attached files and tool results go to that service."""
import asyncio
import base64
import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
from pydantic import Field, ValidationError

from . import network
from .contracts import AppError, Capabilities, Contract, Model, PromptMessage, ProviderConfig
from .llama import LlamaProvider
from .providers import OpenAIProvider, ProviderError, ProviderEvent, ToolReasoning, usage_metrics
from .tool_registry import ToolCall, ToolDelta, ToolOutput

CONTEXT = 128_000        # what current models of these services take at least, for those that do not tell
OTHER = re.compile(r"embed|\btts|whisper|dall-e|moderation|\baudio|realtime|transcri|\bimage|imagen|\bveo|guard|\baqa|\bsora|lyria|\bocr", re.I)


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    base_url: str
    keys: str            # the page where a person makes a key
    images: bool = False


SERVICES = (
    Service("openai", "OpenAI", "https://api.openai.com/v1", "https://platform.openai.com/api-keys", True),
    Service("anthropic", "Anthropic (Claude)", "https://api.anthropic.com/v1", "https://platform.claude.com/settings/keys", True),
    Service("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "https://aistudio.google.com/apikey", True),
    Service("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "https://openrouter.ai/settings/keys"),
    Service("mistral", "Mistral", "https://api.mistral.ai/v1", "https://console.mistral.ai/api-keys"),
    Service("groq", "Groq", "https://api.groq.com/openai/v1", "https://console.groq.com/keys"),
    Service("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "https://platform.deepseek.com/api_keys"),
    Service("xai", "xAI", "https://api.x.ai/v1", "https://console.x.ai", True),
)
PLAN = ProviderConfig(kind="chatgpt", base_url="https://api.openai.com/v1")
MANAGE = "https://chatgpt.com/settings/usage"


def service_of(url: str) -> Service | None:
    return next((service for service in SERVICES if service.base_url == url.rstrip("/")), None)


def name_of(config: ProviderConfig) -> str:
    if config.kind == "chatgpt":
        return "ChatGPT plan"
    found = service_of(config.base_url)
    return found.name if found else urlsplit(config.base_url).hostname or "Cloud"


def refused(status: int, raw: bytes, name: str) -> ProviderError:
    """What a service says about a failure, in words for a person. Its own words only where they help and cannot repeat a key."""
    code, said = "", ""
    try:
        body = json.loads(raw)
        body = body[0] if isinstance(body, list) and body else body
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            code, said = str(error.get("code") or error.get("type") or ""), str(error.get("message") or "")
        elif isinstance(body, dict) and isinstance(body.get("detail"), str):
            said = body["detail"]
    except (ValueError, AttributeError):
        pass
    if code == "subscription_sharing_user_not_eligible":
        return ProviderError("This ChatGPT account cannot be used in other apps. Choose another account, an API key or a model on this PC.", 422)
    if code == "subscription_sharing_usage_limit_exceeded":
        return ProviderError(f"The limit of your ChatGPT plan is reached. See {MANAGE}, or choose a model on this PC.", 422)
    if code in ("subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable"):
        return ProviderError("OpenAI cannot check your ChatGPT plan right now. Try again shortly.", 503)
    if status == 401:
        return ProviderError(f"{name} does not accept the sign-in or key. Enter it again in Settings under Models.", 422)
    if status in (402,) or "quota" in code or "credit" in said.lower():
        return ProviderError(f"{name} says that the account has no credit left.", 422)
    if status == 403:
        said = " ".join(said.split())[:240]
        return ProviderError(f"{name} does not allow this for your account or key." + (f" It said: {said}" if said else ""), 422)
    if status == 404:
        return ProviderError(f"{name} does not know this model or address. Choose another model.", 422)
    if status == 429:
        return ProviderError(f"{name} has too many requests from your account right now. Try again in a minute.", 503)
    if status in (408, 500, 502, 503, 504, 529):
        failure = ProviderError(f"{name} is busy or has a problem. Try again shortly.", 503)
        failure.transient = True
        return failure
    said = " ".join(said.split())[:240]
    return ProviderError(f"{name} refused the request" + (f": {said}" if said else f" (HTTP {status})."), 422)


class Remote:
    """What all of these services share."""
    remote = True
    label = "The service"

    def failure(self, status, raw=b""):
        return refused(status, raw, self.label)

    async def ready(self):
        if network.offline():
            raise ProviderError("Core is offline, so this model cannot be reached. Turn on web access in Settings under Privacy, or choose a model on this PC.", 422)

    async def hardware_sample(self):
        return {}

    async def summarize_title(self, messages, model):
        from contextlib import aclosing

        from .contracts import Settings
        title = ""
        async with aclosing(self.stream(messages, Settings(model=model, max_tokens=2048))) as events:
            async for event in events:
                if event.type == "answer":
                    title += event.text or ""
        return title or None

    async def stream(self, messages, settings):
        async for event in self.stream_with_tools(list(messages), settings, (), allow_calls=False):
            yield event

    async def count_with_tools(self, messages, settings, tools):
        return None

    async def count_prompt(self, messages, settings):
        return None


def checked(calls) -> list[ToolCall]:
    try:
        done = [ToolCall.model_validate(call) for call in calls]
        for call in done:
            json.loads(call.arguments)
    except (ValidationError, ValueError, TypeError):
        raise ProviderError("The model sent an invalid tool call.", 502) from None
    return done


class ChatService(Remote, LlamaProvider):
    """Services with the usual chat endpoint."""

    def __init__(self, client, config, key=""):
        super().__init__(client, config, key)
        self.service = service_of(config.base_url)
        self.label = name_of(config)
        self.thoughts = self.service is not None and self.service.id in ("deepseek", "openrouter")
        self.signed = self.service is not None and self.service.id == "gemini"

    async def list_models(self):
        found = await self._json("GET", self.base_url + "/models", timeout=20)
        result = []
        for item in found.get("data") or []:
            name = item.get("id") if isinstance(item, dict) else None
            if not isinstance(name, str) or not 1 <= len(name) <= 250 or OTHER.search(name):
                continue
            able, shape = item.get("capabilities"), item.get("architecture")
            able = able if isinstance(able, dict) else {}
            if able.get("completion_chat") is False:
                continue
            sees = isinstance(shape, dict) and "image" in (shape.get("input_modalities") or ()) or able.get("vision") is True or bool(self.service and self.service.images)
            takes = item.get("supported_parameters")
            tools = "tools" in takes if isinstance(takes, list) else able.get("function_calling") is not False
            size = next((item[key] for key in ("context_length", "context_window", "max_context_length", "max_model_len") if type(item.get(key)) is int and item[key] > 0),
                        CONTEXT if self.service else 32_768)
            result.append(Model(id=name, context=size, capabilities=Capabilities(native_tools=tools, images=sees)))
        return result

    async def context_of(self, model):
        return CONTEXT

    def generation_parameters(self, settings):
        # Models of these services differ in which controls they accept, so they keep their own.
        return {"max_tokens": settings.max_tokens}

    def messages(self, items, pictures=True):
        out = super().messages(items, pictures)
        for message in out:
            if not self.thoughts:
                message.pop("reasoning_content", None)
            for call in message.get("tool_calls") or ():
                if self.signed:
                    call["extra_content"] = self.extras.get(call["id"]) or {"google": {"thought_signature": "skip_thought_signature_validator"}}
        return out


class ResponsesService(Remote, OpenAIProvider):
    """OpenAI with an API key."""
    label = "OpenAI"
    maker = "openai"

    def _capabilities(self, model_id, metadata=None):
        thinks = bool(re.match(r"o\d|gpt-(?:[5-9]|\d\d)", model_id)) and "chat" not in model_id
        return Capabilities(native_tools=not model_id.startswith("chatgpt-"), images="gpt-3" not in model_id,
                            reasoning=("default", "low", "high") if thinks else ("default",))

    @staticmethod
    def window(name: str) -> int:
        return 16_385 if name.startswith("gpt-3.5") else 8_192 if re.fullmatch(r"gpt-4(-\d{4})?", name) else CONTEXT

    async def list_models(self):
        found = await self._json("GET", self.base_url + "/models", timeout=20)
        rows = [item for item in found.get("data") or [] if isinstance(item, dict) and isinstance(item.get("id"), str)
                and re.match(r"gpt-|o\d|chatgpt-", item["id"]) and not OTHER.search(item["id"]) and not re.search(r"instruct|search", item["id"])]
        rows.sort(key=lambda item: item.get("created") if type(item.get("created")) is int else 0, reverse=True)
        return [Model(id=item["id"], context=self.window(item["id"]), capabilities=self._capabilities(item["id"])) for item in rows]

    def generation_parameters(self, settings):
        options = {"max_output_tokens": settings.max_tokens}
        if settings.reasoning in ("low", "high"):
            options["reasoning"] = {"effort": settings.reasoning}
        return options

    def _input(self, items) -> tuple[str, list[dict]]:
        instructions, out, begun = [], [], False
        for item in items:
            if isinstance(item, ToolReasoning):
                if item.raw and item.raw.get("maker") == self.maker:
                    out.append(item.raw["item"])
            elif isinstance(item, ToolCall):
                out.append({"type": "function_call", **item.model_dump()})
            elif isinstance(item, ToolOutput):
                out.append({"type": "function_call_output", **item.model_dump()})
            elif item.role == "system" and not begun:
                instructions.append(item.content)
                continue
            else:
                shown = [self.pictures[image.id] for image in item.images if image.id in self.pictures]
                role = "developer" if item.role == "system" else item.role
                out.append({"role": role, "content": [*({"type": "input_image", "image_url": url} for url in shown), {"type": "input_text", "text": item.content}]
                            if shown else item.content})
            begun = True
        return "\n\n".join(instructions), out

    def extra(self, settings) -> dict:
        thinks = len(self._capabilities(settings.model).reasoning) > 1
        return {"include": ["reasoning.encrypted_content"]} if thinks else {}

    async def stream_with_tools(self, items, settings, tools, *, allow_calls, required_tool=None):
        instructions, said = self._input(items)
        body = {"model": settings.model, "input": said, "stream": True, "store": False, **self.generation_parameters(settings), **self.extra(settings)}
        if instructions:
            body["instructions"] = instructions
        if tools:
            body["tools"] = [{"type": "function", "name": tool.name, "description": tool.description, "parameters": tool.parameters, "strict": False} for tool in tools]
            body["tool_choice"] = "auto" if allow_calls else "none"
        finished = []
        async for packet in self._events("/responses", body):
            kind, part = packet.get("type"), packet.get("delta")
            if kind == "response.output_text.delta" and isinstance(part, str) and part:
                yield ProviderEvent("answer", text=part)
            elif kind in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta") and isinstance(part, str) and part:
                yield ProviderEvent("reasoning", text=part)
            elif kind == "response.refusal.delta" and isinstance(part, str) and part:
                yield ProviderEvent("answer", text=part)
            elif kind == "response.function_call_arguments.delta" and isinstance(part, str):
                index = packet.get("output_index")
                yield ProviderEvent("tool_delta", tool_delta=ToolDelta(index=index if type(index) is int else None, item_id=str(packet.get("item_id") or "") or None, arguments=part))
            elif kind == "response.output_item.done" and isinstance(packet.get("item"), dict):
                finished.append(packet["item"])
            elif kind in ("error", "response.failed"):
                error = packet.get("error") or (packet.get("response") or {}).get("error") or packet
                raise refused(400, json.dumps({"error": error}).encode(), self.label)
            elif kind in ("response.completed", "response.incomplete"):
                response = packet.get("response") or {}
                if metrics := usage_metrics(response.get("usage") or {}, {}):
                    yield ProviderEvent("metrics", metrics=metrics)
                if kind == "response.incomplete":
                    reason = (response.get("incomplete_details") or {}).get("reason")
                    yield ProviderEvent("finished", finish_reason="length" if reason == "max_output_tokens" else reason or "incomplete")
                    return
                output = response.get("output") or finished
                calls = checked({key: item.get(key) for key in ("call_id", "name", "arguments")} for item in output if item.get("type") == "function_call")
                replay = []
                if calls:
                    left = iter(calls)
                    for item in output:
                        if item.get("type") == "reasoning" and item.get("encrypted_content"):
                            kept = {key: item[key] for key in ("type", "summary", "encrypted_content") if key in item}
                            replay.append(ToolReasoning("", {"maker": self.maker, "item": {"summary": [], **kept}}))
                        elif item.get("type") == "function_call":
                            replay.append(next(left))
                        elif item.get("type") == "message":
                            words = "".join(p.get("text") or "" for p in item.get("content") or () if isinstance(p, dict))
                            if words.strip():
                                replay.append(PromptMessage(role="assistant", content=words))
                yield ProviderEvent("finished", finish_reason="tool_calls" if calls else "stop", replay=tuple(replay))
                return
        raise ProviderError(f"{self.label} stopped before the answer was complete.", 502)


class PlanService(ResponsesService):
    """The person's own ChatGPT plan, through the official sign-in for apps like this one."""
    label = "ChatGPT"
    maker = "chatgpt"

    def __init__(self, client, config, account):
        super().__init__(client, config)
        self.account = account

    async def ready(self):
        await super().ready()
        self.headers = {"Authorization": "Bearer " + await self.account.token(self.client)}

    async def list_models(self):
        found = await self._json("GET", self.base_url + "/models", timeout=20)
        result = []
        for item in found.get("models") or []:
            if isinstance(item, dict) and item.get("visibility") == "list" and isinstance(item.get("slug"), str):
                size = item.get("context_window")
                result.append(Model(id=item["slug"], context=size if type(size) is int and size > 0 else CONTEXT, capabilities=self._capabilities(item["slug"])))
        return result

    def generation_parameters(self, settings):
        # The plan refuses a limit for the length and every sampling control.
        options = super().generation_parameters(settings)
        options.pop("max_output_tokens")
        return options

    def extra(self, settings):
        return {}


class ClaudeService(Remote, OpenAIProvider):
    label = "Anthropic"
    limits: dict[str, int] = {}          # longest answer of each model
    adaptive: set[str] = set()
    efforts: set[str] = set()

    def __init__(self, client, config, key=""):
        super().__init__(client, config)
        self.headers = {"anthropic-version": "2023-06-01", "x-api-key": key}

    async def list_models(self):
        found = await self._json("GET", self.base_url + "/models?limit=100", timeout=20)
        result = []
        for item in found.get("data") or []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            able = item.get("capabilities") or {}

            def can(*path, able=able):
                for step in path:
                    able = able.get(step) if isinstance(able, dict) else None
                return isinstance(able, dict) and able.get("supported") is True
            name, size = item["id"], item.get("max_input_tokens")
            if type(item.get("max_tokens")) is int and item["max_tokens"] > 0:
                self.limits[name] = item["max_tokens"]
            if can("thinking", "types", "adaptive"):
                self.adaptive.add(name)
            if can("effort"):
                self.efforts.add(name)
            result.append(Model(id=name, context=size if type(size) is int and size > 0 else 200_000, capabilities=Capabilities(
                native_tools=True, images=can("image_input"), reasoning=("default", "low", "high") if can("effort") else ("default",))))
        return result

    def generation_parameters(self, settings):
        options = {"max_tokens": min(settings.max_tokens, self.limits.get(settings.model, settings.max_tokens))}
        if settings.model in self.adaptive:
            options["thinking"] = {"type": "adaptive", "display": "summarized"}
        if settings.model in self.efforts and settings.reasoning in ("low", "high"):
            options["output_config"] = {"effort": settings.reasoning}
        return options

    def _messages(self, items, thoughts=True) -> tuple[str, list[dict]]:
        system, out = [], []

        def add(role, *blocks):
            if out and out[-1]["role"] == role:
                out[-1]["content"] += blocks
            else:
                out.append({"role": role, "content": [*blocks]})
        for item in items:
            if isinstance(item, ToolReasoning):
                if thoughts and item.raw and item.raw.get("maker") == "anthropic":
                    add("assistant", item.raw["item"])
            elif isinstance(item, ToolCall):
                add("assistant", {"type": "tool_use", "id": item.call_id, "name": item.name, "input": json.loads(item.arguments)})
            elif isinstance(item, ToolOutput):
                add("user", {"type": "tool_result", "tool_use_id": item.call_id, "content": item.output or "No output."})
            elif item.role == "system" and not out:
                system.append(item.content)
            elif item.content.strip() or item.images:
                for url in (self.pictures[image.id] for image in item.images if image.id in self.pictures):
                    kind, _, data = url.removeprefix("data:").partition(";base64,")
                    add("user", {"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}})
                if item.content.strip():
                    add("assistant" if item.role == "assistant" else "user", {"type": "text", "text": item.content})
        if out and out[0]["role"] == "assistant":
            out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(The chat continues.)"}]})
        return "\n\n".join(system), out

    async def stream_with_tools(self, items, settings, tools, *, allow_calls, required_tool=None):
        def body(thoughts):
            system, messages = self._messages(items, thoughts)
            made = {"model": settings.model, "messages": messages, "stream": True, **self.generation_parameters(settings)}
            # What stays the same between requests is read at a tenth of the price.
            keep = {"cache_control": {"type": "ephemeral"}}
            if system:
                made["system"] = [{"type": "text", "text": system, **keep}]
            if messages and messages[-1]["content"][-1]["type"] in ("text", "tool_result", "image"):
                messages[-1]["content"][-1] = {**messages[-1]["content"][-1], **keep}
            if tools:
                made["tools"] = [{"name": tool.name, "description": tool.description, "input_schema": tool.parameters} for tool in tools]
                made["tool_choice"] = {"type": "auto" if allow_calls else "none"}
            return made
        try:
            async for event in self._read(body(True)):
                yield event
        except ProviderError as error:
            # Earlier thoughts are only accepted while everything before them is unchanged. Core may have shortened old results.
            if "thinking" not in str(error) or not any(isinstance(item, ToolReasoning) and item.raw for item in items):
                raise
            async for event in self._read(body(False)):
                yield event

    async def _read(self, body):
        blocks, reason, used = {}, None, {}
        async for packet in self._events("/messages", body):
            kind, index = packet.get("type"), packet.get("index")
            if kind == "error":
                raise refused(400, json.dumps(packet).encode(), self.label)
            if kind == "message_start":
                used.update((packet.get("message") or {}).get("usage") or {})
            elif kind == "content_block_start":
                blocks[index] = {**(packet.get("content_block") or {}), "json": ""}
            elif kind == "content_block_delta" and index in blocks:
                delta, block = packet.get("delta") or {}, blocks[index]
                if delta.get("type") == "text_delta":
                    block["text"] = block.get("text", "") + delta["text"]
                    yield ProviderEvent("answer", text=delta["text"])
                elif delta.get("type") == "thinking_delta":
                    block["thinking"] = block.get("thinking", "") + delta["thinking"]
                    if delta["thinking"]:
                        yield ProviderEvent("reasoning", text=delta["thinking"])
                elif delta.get("type") == "signature_delta":
                    block["signature"] = block.get("signature", "") + delta["signature"]
                elif delta.get("type") == "input_json_delta":
                    block["json"] += delta["partial_json"]
                    yield ProviderEvent("tool_delta", tool_delta=ToolDelta(index=index, item_id=block.get("id"), arguments=delta["partial_json"]))
            elif kind == "message_delta":
                reason = (packet.get("delta") or {}).get("stop_reason") or reason
                used.update({key: value for key, value in (packet.get("usage") or {}).items() if value is not None})
            elif kind == "message_stop":
                read = [used.get(key) or 0 for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
                yield ProviderEvent("metrics", metrics=usage_metrics({"input_tokens": sum(read), "output_tokens": used.get("output_tokens"),
                                                                      "input_tokens_details": {"cached_tokens": read[1]}}, {}))
                if reason == "refusal":
                    raise ProviderError("The model declined to answer this.", 422)
                replay = []
                if reason == "tool_use":
                    calls = iter(checked({"call_id": b["id"], "name": b["name"], "arguments": b["json"] or "{}"} for b in blocks.values() if b.get("type") == "tool_use"))
                    for block in blocks.values():
                        if block["type"] == "tool_use":
                            replay.append(next(calls))
                        elif block["type"] in ("thinking", "redacted_thinking"):
                            replay.append(ToolReasoning("", {"maker": "anthropic", "item": {key: value for key, value in block.items() if key != "json"}}))
                        elif block["type"] == "text" and block.get("text", "").strip():
                            replay.append(PromptMessage(role="assistant", content=block["text"]))
                yield ProviderEvent("finished", replay=tuple(replay),
                                    finish_reason={"tool_use": "tool_calls", "max_tokens": "length", "model_context_window_exceeded": "length"}.get(reason, "stop"))
                return
        raise ProviderError("Anthropic stopped before the answer was complete.", 502)


# ChatGPT sign-in ---------------------------------------------------------------------------------------------------

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
USE = "chatgpt.tokens.use.direct"
SCOPE = "openid profile email offline_access resource.invoke " + USE
GONE = re.compile(r"invalid_grant|invalid_refresh_token|token_expired|refresh_token_")


def _b64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def signed(token: str, keys: list[dict]) -> dict:
    """The content of an ID token, after its RS256 signature was checked."""
    head, body, mark = token.split(".")
    header = json.loads(_b64(head))
    key = next((k for k in keys if k.get("kid") == header.get("kid") and k.get("kty") == "RSA"), None)
    if header.get("alg") != "RS256" or key is None:
        raise ValueError("unknown signature")
    n, e, signature = int.from_bytes(_b64(key["n"])), int.from_bytes(_b64(key["e"])), _b64(mark)
    size = (n.bit_length() + 7) // 8
    if n.bit_length() < 2048 or len(signature) != size:
        raise ValueError("bad signature")
    digest = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(f"{head}.{body}".encode()).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    if not secrets.compare_digest(pow(int.from_bytes(signature), e, n).to_bytes(size), expected):
        raise ValueError("bad signature")
    return json.loads(_b64(body))


PAGE = ("<!doctype html><meta charset=utf-8><title>Core</title><style>body{{font:17px 'Segoe UI',system-ui,sans-serif;background:#141415;color:#eee;"
        "display:grid;place-items:center;height:90vh}}</style><p>{}</p>")


class Account:
    def __init__(self, vault):
        self.vault, self.lock = vault, asyncio.Lock()
        self.task = self.server = None
        self.detail = ""

    def saved(self) -> dict:
        return self.vault.read().get("chatgpt") or {}

    def keep(self, **values):
        self.vault.update(chatgpt={**self.saved(), **values})

    def status(self) -> dict:
        saved = self.saved()
        waiting = bool(self.task and not self.task.done())
        return dict(state="waiting" if waiting else "ready" if saved.get("refresh") else "out", account=saved.get("email") or "", detail=self.detail,
                    noticed=bool(saved.get("noticed")), manage=MANAGE)

    async def begin(self, client) -> str:
        """The page where the person signs in, in their own browser."""
        if network.offline():
            raise AppError("Core is offline. Turn on web access in Settings under Privacy first.", 422)
        await self.cancel()
        saved = self.saved()
        if not saved.get("host"):
            self.keep(host="urn:uuid:" + str(uuid4()))
            saved = self.saved()
        state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        answer = asyncio.get_running_loop().create_future()

        async def visit(reader, writer):
            try:
                async with asyncio.timeout(10):
                    line = (await reader.readline()).decode("latin1").split(" ")
                    while (await reader.readline()).strip():
                        pass
                url = urlsplit(line[1] if len(line) > 1 else "")
                query = {key: value[0] for key, value in parse_qs(url.query).items()}
                right = line[0] == "GET" and url.path == "/auth/callback" and secrets.compare_digest(query.get("state", "").encode(), state.encode())
                if right and not answer.done():
                    answer.set_result(query)
                text = PAGE.format("You can close this page and go back to Core." if right else "This page is not part of a sign-in.").encode()
                writer.write(f"HTTP/1.1 {'200 OK' if right else '404 Not Found'}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(text)}\r\n"
                             "Referrer-Policy: no-referrer\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + text)
                await writer.drain()
            except (OSError, TimeoutError, ValueError):
                pass
            finally:
                writer.close()
        self.server = await asyncio.start_server(visit, "127.0.0.1", 0, limit=16384)
        back = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/auth/callback"
        known = saved.get("client")
        query = dict(client_id=known or "dynamic_agent_client", ext_agent_host_id=saved["host"], agent_name_hint="Core", response_type="code", redirect_uri=back, scope=SCOPE,
                     resource=RESOURCE, state=state, nonce=nonce, code_challenge_method="S256",
                     code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="))
        self.detail = ""
        self.task = asyncio.create_task(self.finish(client, answer, back, verifier, nonce, known))
        return AUTHORIZE + "?" + urlencode(query)

    async def finish(self, client, answer, back, verifier, nonce, known):
        try:
            async with asyncio.timeout(600):
                found = await answer
            if found.get("error") or not found.get("code"):
                self.detail = "The sign-in was cancelled." if found.get("error") == "access_denied" else "ChatGPT did not complete the sign-in."
                return
            issued = found.get("client_id") or known
            if not issued or issued == "dynamic_agent_client":
                self.detail = "ChatGPT did not register Core. Try again."
                return
            tokens = await self.exchange(client, dict(grant_type="authorization_code", code=found["code"], redirect_uri=back, client_id=issued, code_verifier=verifier, resource=RESOURCE))
            about = (await client.get(ISSUER + "/.well-known/openid-configuration", timeout=20)).json()
            keys = (await client.get(self.own(about["jwks_uri"]), timeout=20)).json()["keys"]
            person = signed(tokens["id_token"], keys)
            aud = person.get("aud")
            if (person.get("iss") != ISSUER or issued not in (aud if isinstance(aud, list) else [aud]) or person.get("nonce") != nonce
                    or not isinstance(person.get("exp"), (int, float)) or person["exp"] < time() - 60):
                raise ValueError("wrong token")
            if USE not in str(tokens.get("scope") or "").split():
                self.detail = "ChatGPT did not allow Core to use your plan."
                return
            self.keep(client=issued, email=str(person.get("email") or "")[:200], **self.times(tokens))
        except TimeoutError:
            self.detail = "The sign-in took too long. Try again."
        except (httpx.HTTPError, AppError, ValueError, KeyError, TypeError, OSError):
            self.detail = "The sign-in did not work. Try again."
        finally:
            self.server.close()

    @staticmethod
    def own(url: str) -> str:
        if urlsplit(url).scheme != "https" or not ("." + (urlsplit(url).hostname or "")).endswith(".openai.com"):
            raise ValueError("foreign address")
        return url

    @staticmethod
    def times(tokens: dict) -> dict:
        lasts = tokens.get("expires_in")
        return dict(access=tokens["access_token"], refresh=tokens["refresh_token"], until=time() + (lasts if isinstance(lasts, (int, float)) else 3600) - 90)

    async def exchange(self, client, form: dict) -> dict:
        response = await client.post(TOKEN, data=form, timeout=30)
        if response.status_code != 200:
            if GONE.search(response.text[:4000]):
                raise AppError("signed out", 401)
            raise ProviderError("ChatGPT could not renew the sign-in. Try again shortly.", 503)
        return response.json()

    async def token(self, client) -> str:
        # One renewal at a time: each refresh token works once.
        async with self.lock:
            saved = self.saved()
            if not saved.get("refresh"):
                raise ProviderError("Sign in to ChatGPT in Settings under Models, or choose a model on this PC.", 422)
            if saved.get("until", 0) > time():
                return saved["access"]
            try:
                fresh = await self.exchange(client, dict(grant_type="refresh_token", refresh_token=saved["refresh"], client_id=saved["client"], resource=RESOURCE))
                self.keep(**self.times({"refresh_token": saved["refresh"], **fresh}))
            except AppError as error:
                if isinstance(error, ProviderError):
                    raise
                self.forget()
                raise ProviderError("Your ChatGPT sign-in has ended. Sign in again in Settings under Models.", 422) from None
            except httpx.HTTPError:
                raise ProviderError("ChatGPT cannot be reached. Check the internet connection.", 503) from None
            return self.saved()["access"]

    def forget(self):
        # The registration of this PC stays, so that the next sign-in is the same app.
        self.vault.update(chatgpt={key: value for key, value in self.saved().items() if key in ("host", "client", "noticed")})

    async def cancel(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def leave(self, client):
        await self.cancel()
        saved = self.saved()
        self.forget()
        self.detail = ""
        if saved.get("refresh") and not network.offline():
            try:
                about = (await client.get(ISSUER + "/.well-known/openid-configuration", timeout=10)).json()
                done = await client.post(self.own(about["revocation_endpoint"]), data=dict(token=saved["refresh"], token_type_hint="refresh_token", client_id=saved["client"]), timeout=10)
                done.raise_for_status()
                return
            except (httpx.HTTPError, ValueError, KeyError, OSError):
                pass
        if saved.get("refresh"):
            self.detail = "Signed out here. ChatGPT could not be told, so also remove Core in the settings of ChatGPT."


# Choosing ----------------------------------------------------------------------------------------------------------

class Key(Contract):
    base_url: str = Field(max_length=500)
    key: str = Field(default="", max_length=1000, repr=False)


class Cloud:
    def __init__(self, vault):
        self.vault, self.account = vault, Account(vault)

    def provider(self, client, config: ProviderConfig):
        if config.kind == "chatgpt":
            return PlanService(client, config, self.account)
        key = (self.vault.read().get("keys") or {}).get(config.base_url, "")
        found = service_of(config.base_url)
        kind = {"openai": ResponsesService, "anthropic": ClaudeService}.get(found.id if found else "", ChatService)
        return kind(client, config, key)

    def save_key(self, url: str, key: str):
        config = ProviderConfig(kind="cloud", base_url=url)
        key = key.strip()
        if any(not 33 <= ord(c) < 127 for c in key):
            raise AppError("That is not a key. Copy it again from the page of the service.", 422)
        keys = {**(self.vault.read().get("keys") or {}), config.base_url: key}
        if not key:
            del keys[config.base_url]
        self.vault.update(keys=keys)

    def listing(self) -> dict:
        saved = self.vault.read()
        keys = saved.get("keys") or {}
        rows = [dict(id=s.id, name=s.name, base_url=s.base_url, keys=s.keys, saved=s.base_url in keys) for s in SERVICES]
        rows += [dict(id="custom", name=urlsplit(url).hostname or url, base_url=url, keys="", saved=True) for url in keys if service_of(url) is None]
        return dict(services=rows, chatgpt=self.account.status(), local=saved.get("local"))

    def leaving(self, old: ProviderConfig, new: ProviderConfig):
        """Remembers the model server on this PC, so that one press goes back to it."""
        if not old.remote and new.remote:
            self.vault.update(local=old.model_dump())


def routes(app, cloud: Cloud, editable):
    @app.get("/api/cloud")
    async def listing():
        return await asyncio.to_thread(cloud.listing)

    @app.put("/api/cloud/key")
    async def key(value: Key):
        editable()
        try:
            await asyncio.to_thread(cloud.save_key, value.base_url, value.key)
        except ValidationError:
            raise AppError("Enter an address that starts with https://.", 422) from None
        return cloud.listing()

    @app.post("/api/cloud/chatgpt")
    async def sign_in():
        return {"url": await cloud.account.begin(app.state.inference)}

    @app.post("/api/cloud/chatgpt/noticed")
    async def noticed():
        cloud.account.keep(noticed=True)
        return cloud.listing()

    @app.delete("/api/cloud/chatgpt")
    async def sign_out():
        editable()
        await cloud.account.leave(app.state.inference)
        return cloud.listing()
