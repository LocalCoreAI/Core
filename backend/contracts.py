from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, ValidationInfo, field_validator, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Text = Annotated[str, StringConstraints(min_length=1, max_length=100_000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ReasoningMode = Literal["default", "instant", "low", "high", "xhigh"]
OptimizationRoute = Literal[
    "greeting", "exact_output", "short_reply", "simple_code", "structured_reasoning", "creative", "default",
    "constrained_optimization", "complex_code", "research",
]
Verification = Literal["off", "auto", "local"]
SpeedComponent = Literal["effort", "output_limit", "thinking_budget", "guidance", "followup"]


class AgentLimits(Contract):
    wall_seconds: Annotated[int, Field(ge=1, le=7200)] | None = None
    calls: Annotated[int, Field(ge=1, le=16)] = 6
    rounds: Annotated[int, Field(ge=2, le=12)] = 5
    reasoning_tokens: Annotated[int, Field(ge=0, le=32768)] | None = None
    verification_attempts: Annotated[int, Field(ge=1, le=6)] = 3

    @model_validator(mode="before")
    @classmethod
    def discard_legacy_deadline(cls, value):
        # Existing preferences and saved turns can still include the old time limit.
        if isinstance(value, dict) and "seconds" in value:
            return {k: v for k, v in value.items() if k != "seconds"}
        return value


class Settings(Contract):
    model: Annotated[str, StringConstraints(strip_whitespace=True, max_length=250)] = ""
    temperature: Annotated[float, Field(ge=0, le=2)] = 0.7
    top_p: Annotated[float, Field(gt=0, le=1)] = 0.95
    top_k: Annotated[int, Field(ge=1, le=64)] | None = None
    min_p: Annotated[float, Field(ge=0, le=1)] | None = None
    repetition_penalty: Annotated[float, Field(ge=0.5, le=2)] | None = None
    presence_penalty: Annotated[float, Field(ge=-2, le=2)] | None = None
    frequency_penalty: Annotated[float, Field(ge=-2, le=2)] | None = None
    seed: Annotated[int, Field(ge=1, le=2**32 - 1)] | None = None
    max_tokens: Annotated[int, Field(ge=1, le=32768)] = 2048
    # "auto" sizes the limit from the loaded context. "fixed" uses max_tokens as entered.
    output: Literal["auto", "fixed"] = "auto"
    context_window: Annotated[int, Field(ge=256, le=1048576)] | None = None
    system_prompt: Annotated[str, StringConstraints(max_length=16000)] = ""
    # Core's own system prompt. Off means none of the four below reach the model either.
    core_prompt: bool = True
    assistant_name: Annotated[str, StringConstraints(max_length=40, pattern=r"^[^\r\n\[\]{}<>]*$")] = ""     # Empty is Core.
    user_name: Annotated[str, StringConstraints(max_length=40)] = ""
    date_awareness: bool = True
    personality: Literal["default", "friendly", "professional", "direct", "playful"] = "default"
    reasoning: ReasoningMode = "default"
    prompt_policy: Literal["default", "efficient"] = "default"
    verbosity: Literal["auto", "concise", "balanced", "detailed"] = "auto"
    optimization: Literal["standard", "speed", "deep"] = "standard"
    context_policy: Literal["keep", "recent"] = "keep"
    answer_reserve: Annotated[int, Field(ge=1, le=32767)] | None = None
    speed_disabled: tuple[SpeedComponent, ...] = Field(default=(), max_length=5)
    verification: Verification = "auto"
    agent: AgentLimits = Field(default_factory=AgentLimits)
    tool_permissions: tuple[Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,40}$")], ...] = Field(default=("sandbox_python", "web_search", "web_read"), max_length=12)
    # "auto" lets searches and their results open without a question. Other addresses still ask.
    web_approval: Literal["ask", "auto"] = "auto"
    # Tokens a Core chat may hold before it is summarized. None picks a size from the loaded context.
    core_context: Annotated[int, Field(ge=8192, le=1048576)] | None = None
    # "auto" lets Core save lasting facts by itself, "ask" saves only what the user asks it to, "off" uses no memories.
    memory: Literal["auto", "ask", "off"] = "auto"
    auto_verify: bool = True
    provider_sampling_defaults: bool = False
    reasoning_budget_tokens: Annotated[int, Field(ge=1, le=32767)] | None = None

    @model_validator(mode="before")
    @classmethod
    def keep_a_chosen_limit(cls, value):
        # Settings saved before the automatic limit existed. Only the old default moves to it.
        if isinstance(value, dict) and "output" not in value and value.get("max_tokens", 2048) != 2048:
            return {**value, "output": "fixed"}
        return value

    def sized_for(self, window: int | None) -> "Settings":
        """Thinking and the answer share this limit, so a small one cuts replies off with most of the context unused."""
        if self.output == "fixed" or not window:
            return self
        room = max(min(window // 2, 32768), min(window, (self.reasoning_budget_tokens or 0) + 1024), 1)
        return self.model_copy(update={"max_tokens": min(room, 32768)})

    def inherit_tool_choices(self, saved: "Settings") -> "Settings":
        # Older clients and one-turn sampler overrides can omit permission fields.
        return self.model_copy(update={
            key: getattr(saved, key)
            for key in ("verification", "auto_verify", "tool_permissions", "web_approval", "agent", "core_context",
                        "assistant_name", "user_name", "date_awareness", "personality")
            if key not in self.model_fields_set
        })

    @model_validator(mode="after")
    def validate_experimental_controls(self):
        if self.provider_sampling_defaults and any(value is not None for value in (
            self.top_k, self.min_p, self.repetition_penalty, self.presence_penalty, self.frequency_penalty, self.seed,
        )):
            raise ValueError("Clear explicit sampler overrides and seed to use provider sampling defaults.")
        if self.reasoning_budget_tokens is not None and (
            self.reasoning == "instant" or (self.output == "fixed" and self.reasoning_budget_tokens >= self.max_tokens)
        ):
            raise ValueError("A thinking budget requires thinking and must be below the total output limit.")
        return self


class ProviderConfig(Contract):
    kind: Literal["polystrata", "openai", "anthropic", "cloud", "chatgpt"] = "polystrata"
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = (
        "http://127.0.0.1:8080/v1"
    )

    @property
    def remote(self) -> bool:
        """Whether chats leave this PC."""
        return self.kind in ("cloud", "chatgpt")

    @field_validator("base_url")
    @classmethod
    def endpoint(cls, value: str, info: ValidationInfo) -> str:
        if any(char.isspace() or ord(char) < 32 for char in value) or "\\" in value:
            raise ValueError("Enter a valid local inference URL.")
        try:
            url = urlsplit(value)
            valid_port = url.port is None or 1 <= url.port <= 65535
        except ValueError:
            raise ValueError("Enter a valid local inference URL.") from None
        if info.data.get("kind") in ("cloud", "chatgpt"):
            if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
                    or url.query or url.fragment or not valid_port):
                raise ValueError("Enter an address that starts with https://, without a key in it.")
            if info.data["kind"] == "chatgpt" and value.rstrip("/") != "https://api.openai.com/v1":
                raise ValueError("A ChatGPT plan works only with OpenAI.")
            return value.rstrip("/")
        if (
            url.scheme not in ("http", "https")
            or url.hostname not in ("127.0.0.1", "localhost", "::1")
            or url.username is not None or url.password is not None
            or url.query or url.fragment or not valid_port
        ):
            raise ValueError("Use a loopback HTTP(S) URL on this computer, without credentials.")
        return value.rstrip("/")


class Capabilities(Contract):
    top_k: bool = False
    min_p: bool = False
    repetition_penalty: bool = False
    presence_penalty: bool = False
    frequency_penalty: bool = False
    seed: bool = False
    reasoning: tuple[ReasoningMode, ...] = ("default",)
    native_prompt_count: bool = False
    reasoning_budget: bool = False
    native_tools: bool = False
    tool_transport: Literal["responses"] | None = None
    named_tool_choice: bool = False
    images: bool = False


class Model(Contract):
    id: str
    context: int | None = None
    capabilities: Capabilities


class ProviderStatus(Contract):
    online: bool
    models: list[Model] = Field(default_factory=list)
    detail: str | None = None
    engine_context: int | None = None
    context_choices: list[int] = Field(default_factory=list)
    context_notes: dict[int,str] = Field(default_factory=dict)


class FoundServer(Contract):
    name: str
    kind: Literal["polystrata", "openai"]
    base_url: str
    models: int
    tools: int        # how many of them say that they can use tools


class NetworkChange(Contract):
    mode: Literal["offline", "local-first", "connected"]


class ContextChange(Contract):
    tokens: Annotated[int, Field(ge=256, le=1048576)]


class ContextChanged(Contract):
    provider: ProviderStatus
    settings: Settings


class UsageDay(Contract):
    day: str
    input: int
    output: int
    replies: int


class UsageWindow(Contract):
    days: int | None
    replies: int
    measured: int
    input_tokens: int | None
    output_tokens: int | None


class Metric(Contract):
    value: float | int
    source: Literal["backend", "app", "derived", "estimate", "backend_sample"]


Metrics = dict[str, Metric]


class ImageRef(Contract):
    id: str
    name: Annotated[str, StringConstraints(max_length=200)] = "Image"
    width: Annotated[int, Field(ge=1, le=20000)]
    height: Annotated[int, Field(ge=1, le=20000)]
    clip: str | None = None         # the video that this picture is the first frame of


class FileRef(Contract):
    id: str
    name: str
    pages: int | None = None


class ReadingNote(Contract):
    """Whether Core gave the model a whole file or only parts of it."""
    name: str
    whole: bool
    detail: str = ""


class PromptMessage(Contract):
    role: Literal["system", "user", "assistant"]
    content: str
    images: tuple[ImageRef, ...] = ()


class HistorySearch(Contract):
    text: Annotated[str, StringConstraints(strip_whitespace=True,min_length=2,max_length=150)]
    project: UUID | None = None
    archived: bool | None = False    # None looks in both


class ConversationTitle(Contract):
    title: Title


class Generate(Contract):
    ask_execution: bool = False
    allow_execution: bool = False
    include_sources: bool = True
    # The person talks with Core and hears the reply.
    spoken: bool = False
    mode: Literal["send", "edit", "regenerate", "continue"] = "send"
    content: Text | None = None
    message_id: UUID | None = None
    settings: Settings | None = None
    tools: tuple[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")], ...] = Field(default=(), max_length=12)
    images: tuple[UUID, ...] = Field(default=(), max_length=8)
    files: tuple[UUID, ...] = Field(default=(), max_length=20)
    verification_tests: Annotated[str, StringConstraints(min_length=1, max_length=12000)] | None = None

    @model_validator(mode="after")
    def validate_action(self):
        if self.verification_tests is not None and not self.verification_tests.strip():
            raise ValueError("Supply test source or omit the checks.")
        if (self.images or self.files) and self.mode not in ("send", "edit"):
            raise ValueError("Attachments belong to a new or edited message.")
        if self.mode in ("regenerate", "continue"):
            if self.content is not None or self.message_id is not None:
                raise ValueError("This action uses the latest conversation turn.")
        elif self.content is None or not self.content.strip():
            raise ValueError("Enter a message.")
        if (self.mode == "edit") != (self.message_id is not None):
            raise ValueError("Select a user message to edit.")
        return self


MessageState = Literal["complete", "running", "cancelled", "error"]


class ToolAvailability(Contract):
    name: str
    display_name: str
    description: str
    permission: str
    confirmation: bool
    unavailable: str | None = None


class VerificationReport(Contract):
    status: Literal["verified", "partially_verified", "failed", "untested"]
    method: str
    provenance: Literal["user", "model", "none"]
    attempt: int
    candidate_sha256: str
    detail: str
    duration_ms: float = 0
    candidate: str | None = None


class AnswerCheck(Contract):
    """One kind of automatic check on a finished answer. Present only when it really ran."""
    kind: Literal["arithmetic", "conclusions", "sources", "setup", "facts"]
    status: Literal["passed", "corrected", "open"]
    count: int
    detail: str = ""


class ProgressNote(Contract):
    """A line the model wrote before using tools. `tools` is how many calls came before it."""
    text: str
    tools: int
    user: bool = False      # the user said this while the work was going on


class ToolRun(Contract):
    approval: UUID | None = None
    name: str
    ok: bool
    output: str
    duration_ms: float
    approval_ms: float | None = None
    timeout_seconds: float | None = None
    call_id: str | None = None
    display_name: str | None = None
    status: Literal["running", "succeeded", "failed", "cancelled", "interrupted"] | None = None
    inputs: dict[str, JsonValue] | None = None
    error_code: str | None = None
    presentation: str | None = None
    activity: str | None = None


class TestCount(Contract):
    """The latest test run of a Core request. `stale` means that code changed afterwards."""
    __test__ = False
    command: str
    passed: int | None = None
    failed: int | None = None
    ok: bool
    stale: bool = False


class WorkReport(Contract):
    """How far a Core request is and what supports its result. Everything here comes from steps that ran."""
    objective: str = ""
    stage: Literal["working", "checking", "fixing", "done"] = "working"
    # none: nothing to check. unchecked: code changed after the last check. ran: it ran. own_tests: tests by the author passed.
    # reviewed: that, and a second reading found nothing. failed: tests fail or a file cannot be used.
    verification: Literal["none", "unchecked", "ran", "own_tests", "reviewed", "failed"] = "none"
    detail: str = ""
    tests: TestCount | None = None
    points: list[str] = Field(default_factory=list)     # what the second reading suspected
    recovered: int = 0
    limits: list[str] = Field(default_factory=list)


class PolicyReport(Contract):
    reasoning: ReasoningMode
    verbosity: Literal["auto", "concise", "balanced", "detailed"]
    verification: Verification
    tool_states: dict[str, str] = Field(default_factory=dict)
    offered_tools: list[str]
    speed_components: list[SpeedComponent]
    tool_mode: Literal["direct", "before_inference", "model_selected"] | None = None
    local_tool: str | None = None
    tool_selection: dict[str, str] = Field(default_factory=dict)
    unavailable_tools: dict[str, str] = Field(default_factory=dict)


class InferenceRound(Contract):
    provider_parameters: dict[str, JsonValue]
    metrics: Metrics = Field(default_factory=dict)
    finish_reason: str | None = None


class PlanStep(Contract):
    kind: Literal["inspect","edit","draft","check","source","answer"]
    label: str


class ContextReport(Contract):
    steps: list[PlanStep] = Field(default_factory=list)
    included_message_ids: list[str]
    included_system_prompt: bool
    context_window: int | None
    prompt_tokens: Metric | None = None
    requested_max_tokens: int
    effective_max_tokens: int
    reserved_template_tokens: int = 0
    provider_context_window: int | None = None
    available_generation_tokens: int | None = None
    requested_reasoning_budget: int | None = None
    effective_reasoning_budget: int | None = None
    answer_reserve_tokens: int | None = None
    reasoning_transition_tokens: int = 0
    omitted_message_ids: list[str] = Field(default_factory=list)
    excerpted_message_id: str | None = None
    estimated_tokens_saved: int = 0
    budget_notes: list[str] = Field(default_factory=list)
    provider_parameters: dict[str, JsonValue] = Field(default_factory=dict)
    optimization_route: OptimizationRoute | None = None
    optimization_revision: int | None = None
    optimization_rationale: str | None = None
    effective_reasoning: ReasoningMode | None = None
    policy: PolicyReport | None = None


class Message(Contract):
    has_artifact: bool = False
    # A Core reply changed files, and their originals are kept for a while.
    has_changes: bool = False
    id: str
    role: Literal["user", "assistant"]
    content: str
    reasoning: str = ""
    status: MessageState = "complete"
    created_at: str
    error: str | None = None
    finish_reason: str | None = None
    metrics: Metrics = Field(default_factory=dict)
    context: ContextReport | None = None
    settings: Settings | None = None
    provider: ProviderConfig | None = None
    tool_runs: list[ToolRun] = Field(default_factory=list)
    selected_tools: tuple[str, ...] = ()
    images: tuple[ImageRef, ...] = ()
    files: tuple[FileRef, ...] = ()
    readings: list[ReadingNote] = Field(default_factory=list)
    verification_tests: str | None = None
    verification_report: VerificationReport | None = None
    checks: list[AnswerCheck] = Field(default_factory=list)
    updates: list[ProgressNote] = Field(default_factory=list)
    work: WorkReport | None = None
    inference_rounds: list[InferenceRound] = Field(default_factory=list)


Space = Literal["thread", "core"]
# "ask" confirms every change, "edit" allows file changes inside the folder, "full" does not ask, "read" changes nothing.
Access = Literal["read", "ask", "edit", "full"]


class NewConversation(Contract):
    kind: Space = "thread"
    folder: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None
    access: Access = "edit"


class Said(Contract):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


GitPath = Annotated[str, StringConstraints(min_length=1, max_length=1000, pattern=r"^[^\x00]+$")]


class GitFile(Contract):
    path: GitPath


class GitCommit(Contract):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000, pattern=r"^[^\x00]+$")]
    paths: Annotated[list[GitPath], Field(min_length=1, max_length=300)]


class GitBranch(Contract):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    new: bool = False


class CoreChange(Contract):
    folder: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)] | None = None
    access: Access | None = None


class Conversation(Contract):
    kind: Space = "thread"
    folder: str | None = None
    access: Access = "edit"
    project_id: str | None = None
    archived: bool = False
    id: str
    title: str
    created_at: str
    updated_at: str


class ConversationDetail(Conversation):
    messages: list[Message]


class GenerationEvent(Contract):
    version: Literal[2] = 2
    type: Literal[
        "generation_started", "reasoning_delta", "answer_delta", "answer_reset", "metrics_update",
        "tool_update", "verification_update", "progress", "checks_update", "work_update", "generation_finished", "generation_cancelled", "generation_error",
    ]
    generation_id: str
    text: str | None = None
    metrics: Metrics | None = None
    context: ContextReport | None = None
    messages: list[Message] | None = None
    message: Message | None = None
    tool_runs: list[ToolRun] | None = None
    verification_report: VerificationReport | None = None
    checks: list[AnswerCheck] | None = None
    updates: list[ProgressNote] | None = None
    work: WorkReport | None = None


class AppError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status
