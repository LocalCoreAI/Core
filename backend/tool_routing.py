"""Deterministic, inspectable selection from the registered tool catalog."""
import re
from dataclasses import dataclass, field

from .contracts import Settings
from .tool_registry import WEB_PERMISSIONS, LocalRequest, Tool, ToolRegistry
from .tools import DISCOVER, REGISTRY

PYTHON_LANGUAGE = re.compile(r"\bpython(?:3(?:\.\d+)?)?\b|(?:`{3})(?:py|python)\b", re.I)
IMPLEMENTATION = re.compile(
    r"\b(?:write|create|implement|build|generate|fix|debug|refactor|complete|rewrite|provide|give me|develop|"
    r"add|make|need|produce|show me|return)\b.{0,100}\b(?:python3?|code|script|function|program|class|module|implementation)\b",
    re.I | re.S,
)
PYTHON_REQUEST = re.compile(
    r"^\s*(?:a\s+)?python\s+(?:function|program|script|class|module|code)\s+(?:to|for|that|which)\b", re.I,
)
EXPLAIN_ONLY = re.compile(r"^\s*(?:(?:please|can you)\s+)*(?:explain|describe|discuss|compare|what (?:is|are)|how does)\b", re.I)
EXECUTION = re.compile(
    r"\b(?:simulate|(?:run|execute) (?:python|(?:this|the|my|these) (?:python|code|script|program|tests?)))\b"
    # "Use Python to compute ...", "Calculate ... with Python", "in your Python sandbox"
    r"|\buse (?:the |your |a )?(?:local )?(?:python|sandbox)(?: sandbox)?\s*(?:,|and|to)\s+(?!(?:write|build|create|make|learn)\b)\w+"
    r"|\b(?:comput|calculat|evaluat|solv|find|count|check|verif|work out|add up)\w*\b[^.!?\n]{0,120}\b(?:in|with|using|via) (?:the |your |a )?python\b(?! (?:script|code|file|program|list|dict|string|function|class|module|project)s?\b)"
    r"|\b(?:in|with|using|via) (?:the |your |a )?(?:python |code )?sandbox\b", re.I)
PYTHON_NAMED = re.compile(r"\b(?:python|sandbox)\b", re.I)
HOW_TO = re.compile(r"^\s*(?:how (?:do|can|could|should|would|to)|what(?:'s| is| are)|why|when|is it|should i)\b", re.I)
NO_TOOLS = re.compile(r"\b(?:no|without(?: using)?|(?:do not|don['’]t|never)\s+(?:use|call))\s+(?:any\s+)?tools?\b", re.I)
NO_EXECUTION = re.compile(
    r"\b(?:do\s+not|don['’]t|without|never|no|avoid|skip)\s+"
    r"(?:(?:actually|ever|even|automatically)\s+)?"
    r"(?:run(?:ning)?|execut(?:e|ing|ion)|test(?:s|ing)?|"
    r"(?:[^.!?\n]{1,45}\s+or\s+)?use\s+(?:the\s+)?(?:python|sandbox)|"
    r"(?:use|using|call|calling)\s+(?:the\s+|any\s+)?(?:python|sandbox|tools?))\b", re.I,
)


NO_WEB = re.compile(
    r"\b(?:do not|don['’]t|without|never|no)\s+(?:(?:any|use|using|do|doing|need to)\s+)*(?:the\s+)?"
    r"(?:search(?:ing|es)?|brows(?:e|ing)|web|internet|online|look(?:ing)? (?:it |this |that )?up)\b|\bfrom (?:your )?memory\b", re.I)
ASKS_WEB = re.compile(
    r"\b(?:search (?:the )?(?:web|internet|online|for)|(?:web|internet|online) search|look (?:it |this |that )?up|google|browse|"
    r"(?:on|from|check) the (?:web|internet))\b|https?://", re.I)


def excludes_execution(text):
    return bool(NO_TOOLS.search(text) or NO_EXECUTION.search(text) or re.search(r"\bno python\b", text, re.I))


def asks_for_python(text: str) -> bool:
    """The person named Python as the tool for this message."""
    head = text[:4000]
    return bool(not excludes_execution(text) and not EXPLAIN_ONLY.match(head) and not HOW_TO.match(head) and not programming_request(head) and
                any(PYTHON_NAMED.search(match[0]) for match in EXECUTION.finditer(head)))


GUI_TARGET = re.compile(r"\b(?:tkinter|pygame|pyqt\d*|pyside\d*|GUI|desktop app|graphical interface|game window)\b",re.I)
SCREEN_GAME = re.compile(
    r"\b(?:snake|tetris|pong|breakout|asteroids|flappy|platformer|arcade|video|2-?d|3-?d)\b[^.\n]{0,24}\bgame\b"
    r"|\b(?:tetris|pong|flappy bird|space invaders|pac-?man|breakout) (?:clone|in python)\b|\b(?:turtle graphics|curses)\b", re.I)
DISPLAY_NOTICE = "The isolated checker cannot display windows or games. Core did not run this. Run it on this PC to try it."
OTHER_TOOLKIT = re.compile(r"\b(?:pygame|pyqt\d*|pyside\d*|kivy|pyglet|wxpython|turtle(?: graphics)?|curses|arcade library)\b", re.I)
WANTS_CHECK = re.compile(r"\b(?:unit ?tests?|tests?|tested|assertions?)\b", re.I)


def screen_program(text: str) -> bool:
    """A program people look at and control, which the isolated checker cannot show."""
    return bool(GUI_TARGET.search(text) or SCREEN_GAME.search(text))


def programming_request(text: str, previous: str = "") -> bool:
    head = text[:4000]
    if re.search(r"\b(?:poem|joke|story|song|haiku|limerick|tutorial)\b.{0,40}\b(?:about|featuring)\b", head, re.I):
        return False
    if re.search(r"\b(?:do not|don['’]t|never)\s+(?:write|create|generate|provide|return)\s+(?:any\s+)?(?:python|code)\b",head,re.I):
        return False
    if re.search(r"\b(?:write|build|create|implement)\s+(?:an?\s+)?(?:javascript|typescript|java|rust|golang|c\+\+)\s+",head,re.I):
        return False
    if EXPLAIN_ONLY.match(head):
        follow = re.search(r"\b(?:and|then)\s+(?:please\s+)?(?:write|implement|create|fix|build)\b", head, re.I)
        if not follow:
            return False
        head = head[follow.start():]
    if PYTHON_REQUEST.match(head) or (PYTHON_LANGUAGE.search(head) and IMPLEMENTATION.search(head)):
        return True
    return bool(PYTHON_LANGUAGE.search(previous[:4000]) and re.match(
        r"^\s*(?:(?:please|can you|now)\s+)*(?:fix|debug|update|refactor|change|extend)\b", head, re.I,
    ))


ASKS_MEMORY = re.compile(r"\b(?:remember|memor(?:y|ies|i[sz]e)|forget|keep in mind|from now on|note that|save (?:this|that)|always|never)\b", re.I)

# Offered with every ordinary message. A fixed set keeps the start of the prompt identical, so the engine can reuse it.
BASICS = ("calculate", "remember", "recall")


@dataclass
class Selection:
    offered: tuple[Tool, ...] = ()
    reasons: dict[str, str] = field(default_factory=dict)
    unavailable: dict[str, str] = field(default_factory=dict)
    answer_tool: Tool | None = None
    check_notice: str | None = None


def match_request(text: str, settings: Settings | None = None) -> LocalRequest | None:
    return REGISTRY.match(text, settings or Settings(verification="auto"))


async def unavailable(tool: Tool, settings: Settings) -> str | None:
    if tool.confirmation:
        return "This tool requires a confirmation interface."
    if not tool.permitted(settings):
        return "Enable local tools and grant the required permission in settings."
    return await tool.availability() if tool.availability else None


async def select_tools(text: str, route: str | None, settings: Settings, explicit: tuple[str, ...],
                       native_tools: bool, *, registry: ToolRegistry = REGISTRY,
                       independent_tests: bool = False, previous: str = "",
                       allow_answer_check: bool = True, basics: bool = False, files: tuple[str, ...] = ()) -> Selection:
    result = Selection()
    if settings.verification == "off" or NO_TOOLS.search(text):
        return result
    head = text[:4000]
    asks_web = bool(ASKS_WEB.search(head)) and not NO_WEB.search(head)
    code_task = programming_request(head, previous)
    searcher = registry.tools.get("web_search")
    if asks_web and searcher and not await unavailable(searcher, settings):
        # The person asked for a lookup first. Writing code from the results comes after it.
        allow_answer_check = False
    no_execution = excludes_execution(text)
    if code_task and not explicit and not independent_tests and (screen_program(head) or screen_program(previous[:4000])):
        # Only tkinter has a stand-in window. Nothing useful can run for other toolkits.
        if not EXECUTION.search(head) and (OTHER_TOOLKIT.search(head) or OTHER_TOOLKIT.search(previous[:4000])):
            no_execution = True
            result.check_notice = DISPLAY_NOTICE
    services = registry.services(head) if native_tools else []
    if any(re.search(rf"\b{re.escape(tool.display_name.split(' · ')[0])}\b", head, re.I) for tool in services):
        # The person named a connected service, so that comes before a check of code.
        allow_answer_check = False
    services = {tool.name for tool in services}
    selected = []
    capability_question = bool(re.search(r"\bcan you (?:run|execute)\b|\b(?:what|which|list|show)\b.{0,50}\b(?:tools?|capabilities)\b|\btools? (?:are )?available\b", head, re.I))
    for name in explicit:
        if name not in registry.tools:
            result.unavailable[name] = "Unknown tool."
    for tool in registry.tools.values():
        if no_execution and tool.permission == "sandbox_python":
            if tool.name in explicit or independent_tests:
                result.unavailable[tool.name] = "The request excludes execution."
            continue
        if tool.name == DISCOVER.name:
            continue
        if tool.permission == "memory" and tool.name not in explicit and (not tool.permitted(settings) or (
                tool.name == "remember" and settings.memory == "ask" and not ASKS_MEMORY.search(head))):
            continue
        web = tool.permission in WEB_PERMISSIONS
        if web and tool.name not in explicit and (NO_WEB.search(head) or (code_task and not asks_web)):
            continue
        automatic = (tool.answer_check and code_task and settings.auto_verify and allow_answer_check and
                     (not independent_tests or len(head)>=280) and not explicit)
        reason = (
            "Selected for this message" if tool.name in explicit else
            "Web access is on" if web and tool.permitted(settings) else
            "Check the proposed implementation" if automatic else
            "Asked about running code" if capability_question and tool.name=="python" else
            "Attached tests" if independent_tests and tool.accepts_attached_tests else
            "Requested computation" if tool.answer_check and (
                (not EXPLAIN_ONLY.match(head) and not HOW_TO.match(head) and EXECUTION.search(head)) or route == "constrained_optimization"
            ) else
            "Attached files" if tool.name in files else
            "Connected service" if tool.name in services else
            "Skills" if tool.name == "use_skill" and native_tools else
            "Always at hand" if basics and tool.name in BASICS else
            "Request matches tool capability" if (not tool.answer_check and not code_task and
                                                     not EXPLAIN_ONLY.match(head) and tool.hint and tool.hint.search(head)) else None
        )
        if reason is None:
            continue
        blocked = ("The selected model cannot call tools." if not (native_tools or automatic)
                   else await unavailable(tool, settings))
        if blocked:
            result.unavailable[tool.name] = blocked
            if (automatic and tool.permitted(settings)) or (independent_tests and tool.accepts_attached_tests):
                result.check_notice = blocked
        elif automatic:
            result.answer_tool = tool
            result.reasons[tool.name] = reason
        else:
            selected.append(tool)
            result.reasons[tool.name] = reason
    if result.answer_tool or (result.check_notice and code_task and not explicit and not independent_tests):
        # Verification runs after streaming the actual answer, even in always-offer mode.
        result.reasons = {result.answer_tool.name: "Check the proposed implementation"} if result.answer_tool else {}
        return result
    if any(tool.name == "python" for tool in selected) and "calculate" not in explicit and asks_for_python(text):
        # With both on offer the model takes the calculator and then says it was Python.
        selected = [tool for tool in selected if tool.name != "calculate"]
        result.reasons.pop("calculate", None)
    if native_tools and (DISCOVER.name in explicit or ((explicit or any(tool.name not in (*BASICS, *files, *services, "use_skill") for tool in selected)) and (
        explicit or route in {"structured_reasoning", "research", "complex_code", "constrained_optimization"}
    ))):
        if any(tool.name != DISCOVER.name and tool not in selected and tool.permitted(settings) and not (no_execution and tool.permission=="sandbox_python")
               for tool in registry.tools.values()):
            selected.append(DISCOVER)
            result.reasons[DISCOVER.name] = "Additional capabilities on demand"
    result.offered = tuple(selected)
    return result
