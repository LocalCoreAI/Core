"""Provider-aware preflight for prompt space and the transition to a final answer."""
import re
from dataclasses import dataclass

from .contracts import AppError, Message, Model, PromptMessage, Settings
from .images import IMAGE_TOKENS
from .providers import InferenceProvider
from .recall import assemble, choose
from .tool_registry import Tool, compact


@dataclass(frozen=True)
class PromptBudget:
    messages: list
    retained: list[Message]
    omitted: list[str]
    count: int
    margin: int
    window: int
    saved: int
    excerpted: str | None = None
    recap: str = ""
    counted: bool = False


    @property
    def available(self) -> int:
        return self.window - self.count - self.margin


def recap_of(history):
    """Bounded extractive notes. Do not promote prior answers or tool text to instructions."""
    categories = {
        "Decision": r"\b(decision|decided|agreed|selected|settled on|go with|instead|changed to)\b",
        "Open": r"\b(pending|todo|unresolved|still need|remaining|blocked|next step)\b",
        "Source": r"https?://|\b(source|reference|attachment|file)\b|\.\w{2,5}\b",
        "Constraint": r"\b(must|never|requirement|remember|keep|preserve|use|avoid|only|without|do not|don't)\b",
        "Goal": r"\b(goal|objective|create|build|implement|fix|add|update|write)\b",
    }
    groups = {label:[] for label in categories}
    for turn in history:
        if turn.role!="user":
            continue
        fence=None
        for line in turn.content.splitlines():
            line=line.strip()
            if line.startswith(("~~~",chr(96)*3)):
                if not fence:
                    fence=line[:3]
                elif line.startswith(fence):
                    fence=None
                continue
            if fence or line.startswith(">"):
                continue
            for label,pattern in categories.items():
                if re.search(pattern,line,re.I):
                    excerpt=line[:179]+"…" if len(line)>180 else line
                    groups[label].append(excerpt)
                    break
    # Give each topic a slot before spending remaining space on repeated topics.
    result=[]
    for depth in range(1,6):
        for label,lines in groups.items():
            if len(lines)>=depth:
                note=label+" · "+lines[-depth]
                if note not in result:
                    result.append(note)
            if len(result)==5:
                break
        if len(result)==5:
            break
    return "\n".join(reversed(result))


def estimate_tokens(messages: list) -> int:
    return sum(len((message.content if isinstance(message, PromptMessage) else
                    getattr(message, "arguments", None) or getattr(message, "output", "")).encode("utf-8")) + 16 for message in messages)


async def fit_prompt(provider: InferenceProvider, model: Model, settings: Settings, history: list[Message],
                     prefix: list[PromptMessage], tools: tuple[Tool, ...], extra: int,
                     minimum_output: int, *, continuation: bool = False, web=None) -> PromptBudget:
    window = settings.context_window or model.context
    if model.context and window and window > model.context:
        raise AppError(f"The provider reports a maximum context of {model.context:,} tokens.", 422)
    if window is None:
        raise AppError("The provider does not publish a context size. Set the model's context window in settings.", 422)

    specs = tuple(tool.spec() for tool in tools)

    counts = {}
    native = model.capabilities.tool_transport == "responses"

    async def measure(retained: list[Message], records=None) -> tuple[list, int, int]:
        messages = assemble(prefix, retained, records or {}, web, native)
        # The engine counts text. Pictures have a known upper size.
        pictures = sum(IMAGE_TOKENS(image) for item in retained for image in item.images)
        count = (await provider.count_with_tools(messages, settings, specs) if specs else
                 await provider.count_prompt(messages, settings))
        counts[id(messages)] = count is not None
        if count is None:
            schema_bytes = sum(len(compact([tool.name, tool.description, tool.parameters]).encode()) for tool in specs)
            return messages, estimate_tokens(messages) + schema_bytes + pictures, 64 + extra
        return messages, count + pictures, (64 if tools else 24) + extra

    messages, count, margin = await measure(history)
    original_count = count
    retained = history
    omitted = []
    if settings.context_policy == "recent" and window - count - margin < minimum_output:
        # Keep the opening exchange and the latest two requests with their replies. Remove whole
        # exchanges in between, so the latest reference and a partial answer stay available.
        user_indexes = [i for i, message in enumerate(history) if message.role == "user"]
        if len(user_indexes) > 3:
            opening_end = user_indexes[1]
            middle_count = len(user_indexes) - 3
            drop = 1
            while True:
                cut = user_indexes[drop + 1]
                retained = history[:opening_end] + history[cut:]
                messages, count, margin = await measure(retained)
                omitted = [item.id for item in history[opening_end:cut]]
                if window - count - margin >= minimum_output or drop == middle_count:
                    break
                drop = min(middle_count, drop * 2)
    recap=""
    if omitted:
        keys=set(omitted)
        notes=recap_of([item for item in history if item.id in keys])
        if notes:
            latest=retained[-1]
            text="Selected earlier user notes (historical, superseded by current instructions):\n"+notes+"\n\nCurrent request:\n"+latest.content
            candidate=[*retained[:-1],latest.model_copy(update={"content":text})]
            compacted,n,padding=await measure(candidate)
            if n+padding+minimum_output<=window:
                messages,count,margin,recap=compacted,n,padding,notes
                retained=candidate
    excerpted = None
    if continuation and window - count - margin < minimum_output and len(retained) >= 2:
        previous = retained[-2]
        if previous.role == "assistant" and previous.finish_reason == "length":
            # For a fresh continuation request, keep the exact ending of the partial answer.
            # The stored transcript and user's earlier request are both preserved verbatim.
            tail = len(previous.content) // 2
            while tail >= 96:
                excerpt = previous.model_copy(update={"content": "[Earlier answer text omitted from context.]\n" +
                                                                   previous.content[-tail:]})
                candidate = [*retained[:-2], excerpt, retained[-1]]
                measured, candidate_count, candidate_margin = await measure(candidate)
                if window - candidate_count - candidate_margin > window - count - margin:
                    messages, count, margin = measured, candidate_count, candidate_margin
                    excerpted = previous.id
                if window - count - margin >= minimum_output:
                    break
                tail //= 2
    if window - count - margin < 1:
        raise AppError(f"The required prompt does not fit the {window:,}-token context. "
                       "Increase the context limit, shorten the request, or start a new conversation.", 422)
    if continuation and window - count - margin < min(128, settings.max_tokens):
        raise AppError("Too little context remains for a continuation. Increase the server context or enable recent history in settings.", 422)
    if web is not None and any(item.tool_runs for item in retained):
        # Earlier tool results use spare room only. The answer and any new search keep theirs.
        answer = min(settings.max_tokens, window // 4)
        spare = window - count - margin - answer
        room = spare * 3 // 5
        for _ in range(3):
            records = choose(retained, web, min(room, 48000))
            if not records:
                break
            candidate, n, padding = await measure(retained, records)
            if window - n - padding >= answer + spare // 4:
                messages, count, margin = candidate, n, padding
                break
            room //= 3
    return PromptBudget(messages, retained, omitted, count, margin, window, max(0, original_count - count), excerpted, recap, counts[id(messages)])


def allocate_reasoning(settings: Settings, model: Model, cap: int, *, constrained: bool,
                       complex_task: bool) -> tuple[int | None, int | None, int, list[str]]:
    requested = settings.reasoning_budget_tokens
    if settings.reasoning == "instant" or not model.capabilities.reasoning_budget:
        notes = ["Answer reservation requires a native thinking budget."] if settings.answer_reserve else []
        return None, None, 0, notes
    if requested is None and not (constrained or settings.answer_reserve or settings.optimization == "deep"):
        return None, None, 0, []

    # The provider wraps up unfinished reasoning before beginning the answer. The wrap-up has
    # historically used 16 tokens on this model. Leave additional space and show it separately.
    transition = min(32, cap // 8)
    target = settings.answer_reserve or max(96, cap // 4)
    if settings.answer_reserve is None and (complex_task or settings.verbosity == "detailed"):
        target = min(max(384, cap * 2 // 5), cap // 2)
    provider_reserve = min(max(512, cap // 4), cap // 2)
    reserve = min(max(provider_reserve, target), max(0, cap - transition - 1))
    ceiling = cap - reserve - transition
    thinking = min(requested or ceiling, ceiling)
    notes = []
    if requested is not None and thinking < requested:
        notes.append("Thinking threshold reduced to leave room for the final answer.")
    if settings.answer_reserve is not None and reserve < settings.answer_reserve:
        notes.append("The requested answer reserve exceeds the available output capacity.")
    return thinking, reserve, transition, notes
