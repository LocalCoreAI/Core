"""Give the model its own earlier tool calls back.

A chat stores each call with its result. Without them in the prompt, the model sees an answer full of facts and no
search behind it, and concludes that it made everything up.
"""
from .contracts import Message, PromptMessage, ToolRun
from .tool_registry import ToolCall, ToolOutput, compact
from .web_tools import Sources, WebTurn, linked, plain, uncite

WEB = ("web_search", "read_page")
FULL, SHORT = "full", "short"
LATER = "(You had the complete result when you wrote the reply below. Core shortened this copy afterwards to save space.)"


def sources_of(run: ToolRun) -> Sources | None:
    if run.name not in WEB:
        return None
    try:
        return Sources.model_validate_json(run.output)
    except ValueError:
        return None


def web_memory(history: list[Message]) -> WebTurn:
    """Number every source in the chat once, in order, so [3] keeps its meaning in later replies."""
    web = WebTurn(earlier={url for item in history for url in linked(item.content)})
    for item in history:
        for run in item.tool_runs:
            for source in (found.sources if (found := sources_of(run)) else ()):
                web.number(source.url)
    return web


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + " … [shortened afterwards]"


def trim(value, limit: int):
    if isinstance(value, str):
        return clip(value, limit)
    if isinstance(value, list):
        return [trim(item, limit) for item in value[:20]]
    if isinstance(value, dict):
        return {key: trim(item, limit) for key, item in value.items()}
    return value


def result_text(run: ToolRun, web: WebTurn, level: str, used: set[str] = frozenset()) -> str:
    found = sources_of(run)
    if found is None:
        return clip(run.output, 2000 if level == FULL else 300) or run.error_code or "No output."
    excerpt = 9000 if level == FULL else 280 if run.name == "read_page" else 0
    listed, note = found.sources, found.note
    if level == SHORT and run.name == "web_search":
        # The sources a reply relied on matter later. The rest of the list does not.
        listed = [source for source in listed if source.url in used] or listed[:2]
        if left := len(found.sources) - len(listed):
            note = f"{len(found.sources)} results. {left} are left out of this copy."
    text = plain(found.model_copy(update={"note": note, "sources": [
        source.model_copy(update={"id": web.number(source.url), "text": clip(source.text, excerpt) if excerpt else ""})
        for source in listed]}), reminder=False)
    return f"{text}\n\n{LATER}" if level == SHORT else text


def replay(message: Message, web: WebTurn, level: str) -> list[ToolCall | ToolOutput]:
    items, used = [], linked(message.content)
    for index, run in enumerate(message.tool_runs):
        if run.status == "running":
            continue
        call_id = f"past_{message.id.replace('-', '')[:32]}_{index}"
        arguments = compact(trim(run.inputs or {}, 1500 if level == FULL else 200))
        items += [ToolCall(call_id=call_id, name=run.name, arguments=arguments),
                  ToolOutput(call_id=call_id, output=result_text(run, web, level, used))]
    return items


def size(items) -> int:
    """A cautious token count."""
    return sum((len(item.arguments) if isinstance(item, ToolCall) else len(item.output)) * 2 // 5 + 24 for item in items)


def choose(history: list[Message], web: WebTurn, room: int) -> dict[str, list]:
    """Keep recent results whole and shorten older ones. When space runs out, the oldest go first."""
    used = [item for item in history if item.role == "assistant" and item.tool_runs]
    kept, spent = {}, 0
    # Every turn gets its short form before any gets its full text.
    for item in reversed(used):
        short = replay(item, web, SHORT)
        if spent + size(short) > room:
            break
        if short:
            kept[item.id] = short
            spent += size(short)
    for item in reversed(used):
        if item.id not in kept:
            break
        full = replay(item, web, FULL)
        extra = size(full) - size(kept[item.id])
        if spent + extra > room:
            break
        kept[item.id] = full
        spent += extra
    return kept


def assemble(prefix: list[PromptMessage], history: list[Message], records: dict[str, list], web: WebTurn,
             native: bool) -> list:
    """Put each call and result just before the reply that used it."""
    messages, log = list(prefix), ""
    for item in history:
        past = records.get(item.id)
        content = uncite(item.content, web) if past else item.content
        if past and native:
            messages += past
        elif log and item.role == "user":
            content = log + "\n\n" + content
            log = ""
        messages.append(PromptMessage(role=item.role, content=content, images=item.images))
        if past and not native:
            log = "Core's record of the tools you used for your last reply:\n" + "\n".join(
                f"{part.name} {part.arguments}" if isinstance(part, ToolCall) else part.output for part in past)
    return messages
