"""Deterministic, opt-in policies for the current shared inference harness."""
import re
from dataclasses import dataclass
from .contracts import Capabilities, OptimizationRoute, ReasoningMode, Settings, SpeedComponent


OPTIMIZATION_REVISION = 4


@dataclass(frozen=True)
class Decision:
    route: OptimizationRoute = "default"
    effort: ReasoningMode | None = None
    output_limit: int | None = None
    thinking_limit: int | None = None
    guidance: str = ""


@dataclass(frozen=True)
class OptimizationPlan:
    settings: Settings
    route: OptimizationRoute | None = None
    guidance: str = ""
    components: tuple[SpeedComponent, ...] = ()
    rationale: str = ""


GREETING = re.compile(r"(?:hi|hello|hey|good (?:morning|afternoon|evening))[!,.?\s]*", re.I)
EXACT_OUTPUT = re.compile(r"\b(?:return|output|answer|respond with) (?:only|exactly)\b|\breturn them separated only by\b", re.I)
EXACT_SINGLE = re.compile(r"\b(?:what is \d+ (?:times|plus|minus) \d+|return exactly the following|reverse the order of these|in which year|which planet|name the (?:sugar|element))\b", re.I)
MATH_WORDS = re.compile(r"\b(?:probability|derive|prove|likelihood|equation|culprit|diagnostic|deduc\w*)\b", re.I)
CODE = re.compile(r"\b(?:write|create) (?:me )?(?:a |one )?(?:short |simple )?(?:python )?(?:script|function|program)\b", re.I)
COMPLEX_CODE = re.compile(r"\b(?:concurren\w*|async|thread\w*|complexity|performance|security|test\w*|assert\w*|production|integrat\w*|benchmark\w*|framework\w*|several|two|three|multiple|alternatives|database|api)\b", re.I)
CREATIVE = re.compile(r"\b(?:write|tell|compose)\b.*\b(?:essay|scene|poem|short story|story|monologue|monologues)\b", re.I | re.S)
SUBPART = re.compile(r"^[ \t]*\d{1,2}[.)][ \t]+", re.M)
INSTRUCTIONS = re.compile(r"\b(?:detailed|exhaustive|comprehensive|long|many|at least|explain|step[- ]by[- ]step)\b", re.I)
SHORT_REPLY = re.compile(r"\b(?:give|write|suggest) (?:me )?one (?:short |brief )?(?:text|message|reply) I can send\b", re.I)
FOLLOWUP_WRITING = re.compile(r"^(?:now\s+)?(?:write|draft|compose) (?:an? |the )?(?:counter[- ]?(?:essay|argument)|rebuttal)\b", re.I)
ARGUMENT_CONTEXT = re.compile(r"\b(?:essay|argument|claim|thesis|rebuttal|position)\b", re.I)
SCHEDULE = re.compile(r"\b(?:schedul\w*|makespan|assignment|allocation|optim(?:al|iz\w*))\b", re.I)
CONSTRAINTS = re.compile(r"\b(?:depend\w*|constraint\w*|precede\w*|deadline\w*|machine\w*|worker\w*|capacity|before|after|must|minim\w*)\b", re.I)
DEBUG_OR_DESIGN = re.compile(r"\b(?:debug\w*|regression|deadlock|race condition|traceback|stack trace|architecture|refactor\w*)\b", re.I)
RESEARCH = re.compile(r"\b(?:research|compare|verify|fact.check)\b", re.I)
EVIDENCE = re.compile(r"\b(?:evidence|sources|citations|primary literature|benchmarks)\b", re.I)
RATIONALES = {
    "greeting": "A standalone greeting calls for a brief reply.",
    "exact_output": "The request specifies a strict output format.",
    "short_reply": "The request asks for one short message.",
    "simple_code": "The prompt asks for one implementation with few additional requirements.",
    "creative": "The requested deliverable is prose or a creative piece.",
    "structured_reasoning": "The prompt asks for multiple linked calculations or a derivation.",
    "constrained_optimization": "The prompt combines scheduling or optimization with multiple constraint terms.",
    "complex_code": "The request combines debugging or architecture with implementation or diagnosis evidence.",
    "research": "The request asks for comparison or verification with evidence.",
    "default": "The request did not match a specialized route.",
}


def classify(text: str, *, is_followup: bool) -> Decision:
    if SCHEDULE.search(text) and len({match.lower() for match in CONSTRAINTS.findall(text)}) >= 3:
        return Decision("constrained_optimization", "high", thinking_limit=4096,
                        guidance="Identify the constraints, produce a feasible candidate, and verify feasibility and the optimality bound before claiming an optimum.")
    if DEBUG_OR_DESIGN.search(text) and (COMPLEX_CODE.search(text) or "```" in text):
        return Decision("complex_code", "high", thinking_limit=4096,
                        guidance="Trace the failure or design constraints and verify the proposed change against concrete cases.")
    if RESEARCH.search(text) and EVIDENCE.search(text):
        return Decision("research", "high", thinking_limit=3072,
                        guidance="Ground conclusions in available evidence and identify claims that still require verification.")
    if is_followup or len(text) > 6000:
        return Decision()
    if GREETING.fullmatch(text):
        return Decision("greeting", "instant", output_limit=64)
    if EXACT_OUTPUT.search(text):
        easy = len(text) <= 240 and bool(EXACT_SINGLE.search(text)) and not INSTRUCTIONS.search(text)
        return Decision(
            "exact_output", "instant" if easy else None, output_limit=128 if easy else None,
            guidance="For an exact-output request, the final answer must contain only the requested value.",
        )
    if MATH_WORDS.search(text) and (
        len(SUBPART.findall(text)) >= 2
        or re.search(r"\b(?:possible culprit|consistent with|derive a formula)\b", text, re.I)
    ):
        return Decision(
            "structured_reasoning", "high", thinking_limit=3072,
            guidance="Use one item per requested part. Put the result first in each item and give one sufficient derivation or case check. Omit a separate setup, alternate derivations, and recap unless requested.",
        )
    if len(text) <= 240 and SHORT_REPLY.search(text) and not INSTRUCTIONS.search(text):
        return Decision("short_reply", "instant", guidance="Give just the sendable message.")
    if len(text) <= 260 and CODE.search(text) and not (COMPLEX_CODE.search(text) or INSTRUCTIONS.search(text)):
        return Decision(
            "simple_code", "instant",
            guidance="When the user leaves implementation choices open, provide one working implementation and the commands needed to run it.",
        )
    if len(text) <= 700 and CREATIVE.search(text) and not MATH_WORDS.search(text):
        return Decision(
            "creative", "instant",
            guidance="Start the requested piece directly. Follow the requested length and style and leave room for a complete ending.",
        )
    return Decision()


def optimize(
    settings: Settings, capabilities: Capabilities, user_text: str, *, is_followup: bool,
    previous_user: str = "",
) -> OptimizationPlan:
    if settings.optimization == "standard":
        return OptimizationPlan(settings)
    text = user_text.strip()
    disabled = set(settings.speed_disabled)
    components: list[SpeedComponent] = []
    decision = classify(text, is_followup=is_followup)
    deep = settings.optimization == "deep"
    if (is_followup and "followup" not in disabled and len(text) <= 400 and
            FOLLOWUP_WRITING.match(text) and ARGUMENT_CONTEXT.search(previous_user[:6000])):
        decision = Decision("creative", guidance=(
            "Address the earlier position directly. Represent it accurately, develop the strongest relevant "
            "counterpoints, and leave room for a complete conclusion."
        ))
        components.append("followup")
    automatic_effort = settings.reasoning == "default" and settings.reasoning_budget_tokens is None
    effort = settings.reasoning
    preferred_effort = "high" if deep and decision.effort != "instant" else decision.effort
    if automatic_effort and "effort" not in disabled and preferred_effort in capabilities.reasoning:
        effort = preferred_effort
        components.append("effort")
    ceiling = settings.max_tokens
    if (automatic_effort and "output_limit" not in disabled and effort == "instant" and
            decision.output_limit is not None and decision.output_limit < ceiling):
        ceiling = min(ceiling, decision.output_limit)
        components.append("output_limit")
    thinking_limit = settings.reasoning_budget_tokens
    if (effort in ("low", "high", "xhigh") and automatic_effort and "thinking_budget" not in disabled and
            capabilities.reasoning_budget and decision.thinking_limit is not None and ceiling >= 256):
        thinking_limit = min(ceiling - 1, decision.thinking_limit * (3 if deep else 2) // 2)
        components.append("thinking_budget")
    guidance = decision.guidance if settings.verbosity == "auto" and "guidance" not in disabled else ""
    if guidance and decision.route != "exact_output" and EXACT_OUTPUT.search(text):
        guidance += " Deliver only the requested format. For raw JSON, omit Markdown fences and surrounding prose."
    if guidance:
        components.append("guidance")
    tuned = settings.model_copy(update={
        "reasoning": effort, "max_tokens": ceiling, "reasoning_budget_tokens": thinking_limit,
    })
    return OptimizationPlan(tuned, decision.route, guidance, tuple(components), RATIONALES[decision.route])
