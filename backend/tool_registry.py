"""Application-owned contracts and execution for local tools."""
import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from time import monotonic
from typing import Annotated, Literal

from pydantic import BaseModel, JsonValue, StringConstraints, TypeAdapter, ValidationError

from .contracts import Contract, Settings, ToolRun, VerificationReport

ToolName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
CallId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
MAX_WIRE_ARGUMENTS = 100_000
WEB_PERMISSIONS = ("web_search", "web_read")


class ToolCall(Contract):
    call_id: CallId
    name: ToolName
    arguments: Annotated[str, StringConstraints(max_length=MAX_WIRE_ARGUMENTS)]


class ToolOutput(Contract):
    call_id: CallId
    output: str


class ToolDelta(Contract):
    index: int | None = None
    item_id: str | None = None
    arguments: str


class ToolFailure(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


@dataclass(frozen=True)
class ToolLimits:
    timeout: float = 0.5
    argument_bytes: int = 4096
    result_bytes: int = 512
    feedback_bytes: int = 2400
    resources: tuple[str, ...] = ("bounded in-process computation",)


@dataclass(frozen=True)
class LocalRequest:
    call: ToolCall
    explain: bool = False


@dataclass
class ToolContext:
    settings: Settings
    trusted_tests: str | None = None
    request: str = ""
    checked_answer: str | None = None
    fallback_answer: str | None = None
    checking_answer: bool = False
    verify_answer: Callable[[str], Awaitable[None]] | None = None
    activity: Callable[[str], None] | None = None
    state: dict = field(default_factory=dict)
    cache: dict[tuple[str, str], BaseModel] = field(default_factory=dict)
    verification: VerificationReport | None = None
    verification_attempts: int = 0
    discover: Callable[[tuple[str, ...]], Awaitable[dict]] | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict


@dataclass(frozen=True)
class Tool:
    name: str
    display_name: str
    description: str
    arguments: type[BaseModel]
    output: type[BaseModel]
    handler: Callable[[BaseModel, ToolContext], BaseModel | Awaitable[BaseModel]]
    invalid_input: str = "Check the tool arguments against its schema."
    permission: str = "local_compute"
    limits: ToolLimits = ToolLimits()
    side_effects: bool = False
    confirmation: bool = False
    cacheable: bool = False
    parallel_safe: bool = False
    capabilities: frozenset[str] = frozenset()
    hint: re.Pattern | None = None
    direct: Callable[[str], tuple[dict, bool] | None] | None = None
    availability: Callable[[], Awaitable[str | None]] | None = None
    present: str | None = None
    title: str | None = None
    show_inputs: bool = True
    input_summary: Callable[[BaseModel], dict[str, JsonValue]] | None = None
    feedback: Callable[[BaseModel], dict | str] | None = None
    # Rewrites arguments into what will really happen, before anyone is asked to approve it.
    resolve: Callable[[BaseModel, ToolContext], BaseModel] | None = None
    # With web_approval "auto", calls that fail this check still ask.
    trusted: Callable[[BaseModel, ToolContext], bool] | None = None
    accepts_attached_tests: bool = False
    answer_check: Callable[[str], dict | None] | None = None
    answer_precheck: Callable[[dict, ToolContext], VerificationReport | None] | None = None
    activity: str | None = None
    success: Callable[[BaseModel], bool] | None = None

    def spec(self) -> ToolSpec:
        schema = self.arguments.model_json_schema()
        schema.pop("title", None)
        return ToolSpec(self.name, self.description, schema)

    def permitted(self, settings: Settings) -> bool:
        return (
            settings.verification != "off" and not self.confirmation and
            (self.permission == "local_compute" or self.permission in settings.tool_permissions)
        )

    def asks(self, args: BaseModel, context: ToolContext) -> bool:
        if self.permission == "mcp":
            return True
        return self.permission in WEB_PERMISSIONS and not (
            context.settings.web_approval == "auto" and (self.trusted is None or self.trusted(args, context)))

    def parse(self, raw: str) -> BaseModel:
        if len(raw.encode("utf-8")) > self.limits.argument_bytes:
            raise ValueError("Arguments are too large")
        return self.arguments.model_validate(json.loads(
            raw, object_pairs_hook=unique_fields, parse_constant=reject_constant,
        ), strict=True)


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate argument fields")
    return fields


def reject_constant(value: str):
    raise ValueError(f"Invalid JSON literal: {value}")


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool]):
        self.tools = {}
        for tool in tools:
            TypeAdapter(ToolName).validate_python(tool.name)
            if tool.name in self.tools:
                raise ValueError(f"Duplicate tool: {tool.name}")
            if tool.side_effects and (tool.cacheable or tool.parallel_safe):
                raise ValueError(f"Side-effecting tool cannot be cached or parallel: {tool.name}")
            self.tools[tool.name] = tool

    def match(self, text: str, settings: Settings) -> LocalRequest | None:
        text = text.strip()
        if len(text) > 2300:
            return None
        for tool in self.tools.values():
            if tool.direct and tool.permitted(settings) and (match := tool.direct(text)):
                args, explain = match
                payload = compact(args)
                if len(payload.encode("utf-8")) <= tool.limits.argument_bytes:
                    return LocalRequest(ToolCall(call_id="local_request", name=tool.name, arguments=payload), explain)
        return None


def failed(run: ToolRun, code: str, detail: str) -> None:
    run.ok = False
    run.status = "cancelled" if code == "cancelled" else "failed"
    run.error_code = code
    run.output = compact({"error": detail, "code": code})


def record_for(call: ToolCall, tool: Tool | None) -> ToolRun:
    return ToolRun(
        call_id=call.call_id, name=call.name, display_name=tool.display_name if tool else call.name,
        presentation=tool.present if tool else None, activity=tool.activity if tool else None,
        ok=False, status="running", output="", duration_ms=0,
    )


async def execute(
    call: ToolCall, allowed: tuple[Tool, ...], context: ToolContext | None = None,
    *, run: ToolRun | None = None, result_bytes: int | None = None,
) -> tuple[ToolOutput, ToolRun]:
    context = context or ToolContext(Settings(verification="auto"))
    tool = next((tool for tool in allowed if tool.name == call.name), None)
    run = run if run is not None else record_for(call, tool)
    started = monotonic()
    value = None
    output = ""
    try:
        if tool is None or not tool.permitted(context.settings):
            raise ToolFailure("unavailable", "This tool is unavailable for the request.")
        run.timeout_seconds = tool.limits.timeout
        if tool.name == "workspace":
            from .tool_routing import excludes_files
            if excludes_files(context.request):
                raise ToolFailure("chat_only", "Task files are disabled for this chat-only request.")
        try:
            args = tool.parse(call.arguments)
        except (ValueError, RecursionError, UnicodeError) as error:
            if isinstance(error, ValidationError):
                errors = error.errors(include_input=False, include_url=False, include_context=False)
                hint = " ".join(f"{'.'.join(map(str, e['loc']))[:80] or 'arguments'}: {e['msg']}."
                                for e in errors[:3])
            elif isinstance(error, json.JSONDecodeError):
                hint = f"Invalid JSON at character {error.pos}. {error.msg}."
            elif len(call.arguments.encode(errors="replace")) > tool.limits.argument_bytes:
                hint = f"Maximum argument size is {tool.limits.argument_bytes} bytes."
            else:
                hint = "Use a JSON object with unique keys and finite values."
            raise ToolFailure("invalid_arguments", f"{hint[:320]} {tool.invalid_input}") from None
        if tool.resolve:
            args = tool.resolve(args, context)
        if tool.show_inputs or tool.input_summary:
            inputs = tool.input_summary(args) if tool.input_summary else args.model_dump(mode="json")
            # Preserve bounded implementations for inspection after a correction.
            # Model feedback uses the tool's separate compact projection.
            limit = tool.limits.argument_bytes if tool.answer_check else 4096
            run.inputs = inputs if len(compact(inputs).encode()) <= limit else {"preview": compact(inputs)[:1000]}
        sandbox_request = tool.permission == "sandbox_python" and context.state.get("ask_execution")
        if sandbox_request or tool.asks(args, context):
            if sandbox_request and context.state.get("sandbox_denied"):
                raise ToolFailure("denied", "Execution was declined. Finish without running more code.")
            approve = context.state.get("approve")
            before = monotonic()
            summary = run.inputs
            try:
                # Only the live decision receives full arguments. Restore the bounded
                # history projection even if the waiter is cancelled.
                run.inputs = args.model_dump(mode="json")
                if sandbox_request:
                    if context.trusted_tests:
                        run.inputs["attached_tests"] = context.trusted_tests
                    elif call.name == "python" and not args.tests and context.state.get("model_tests"):
                        run.inputs["prior_model_tests"] = context.state["model_tests"]
                    if call.name == "workspace" and context.state.get("workspace"):
                        run.inputs["current_virtual_files"] = context.state["workspace"].files.copy()
                    if call.name == "python" and context.state.get("python_files"):
                        run.inputs["prior_virtual_files"] = context.state["python_files"]
                allowed_once = approve is not None and await approve(run)
            finally:
                run.inputs = summary
                run.approval_ms = round((monotonic() - before) * 1000, 3)
            if not allowed_once:
                if sandbox_request:
                    context.state["sandbox_denied"] = True
                raise ToolFailure("denied", "The operator did not authorize this operation.")
        async with asyncio.timeout(tool.limits.timeout):
            await asyncio.sleep(0)
            key = (tool.name, json.dumps(args.model_dump(mode="json"), sort_keys=True))
            value = context.cache.get(key)
            if value is None:
                try:
                    value = tool.handler(args, context)
                    if isinstance(value, Awaitable):
                        value = await value
                except (ValueError, ArithmeticError, SyntaxError, RecursionError):
                    raise ToolFailure("invalid_arguments", tool.invalid_input) from None
                value = tool.output.model_validate(
                    value.model_dump() if isinstance(value, BaseModel) else value, strict=True,
                )
                if tool.cacheable:
                    context.cache[key] = value
            output = value.model_dump(mode="json", exclude_none=True)
            run.output = compact(output)
            if len(run.output.encode("utf-8")) > tool.limits.result_bytes:
                raise ToolFailure("output_limit", "The tool result exceeded its size limit.")
            run.ok = tool.success(value) if tool.success else True
            run.status = "succeeded" if run.ok else "failed"
            if not run.ok:
                run.error_code = "unsuccessful_result"
            output = tool.feedback(value) if tool.feedback else run.output
            if not isinstance(output, str):
                output = compact(output)
    except asyncio.CancelledError:
        failed(run, "cancelled", "Tool execution cancelled.")
        raise
    except TimeoutError:
        failed(run, "timeout", f"The tool exceeded its {tool.limits.timeout:g}s time limit.")
    except ToolFailure as error:
        failed(run, error.code, str(error))
    except Exception:
        failed(run, "execution_failed", "The tool failed internally.")
    finally:
        run.duration_ms = round((monotonic() - started) * 1000, 3)

    if run.error_code != "unsuccessful_result" and not run.ok:
        output = run.output
    if result_bytes is not None and len(output.encode()) > result_bytes:
        preview = output.encode()[:max(0, result_bytes // 2 - 64)].decode("utf-8", errors="ignore")
        output = compact({"truncated": True, "preview": preview})
    return ToolOutput(call_id=call.call_id, output=output), run

