"""Core's single registration point."""
import re
from typing import Annotated

from pydantic import Field

from .builtin_tools import CALCULATOR, CLOCK, CONVERTER, JSON_VALIDATOR, PALETTE
from .contracts import Contract
from .documents import FILE_TOOLS
from .memory import RECALL, REMEMBER
from .artifacts import WORKSPACE
from .python_tool import PYTHON
from .web_tools import WEB
from .tool_registry import Tool, ToolContext, ToolFailure, ToolLimits, ToolName, ToolRegistry


class DiscoveryArguments(Contract):
    capabilities: Annotated[list[ToolName], Field(min_length=1, max_length=4)]


class DiscoveryResult(Contract):
    enabled: list[str]
    unavailable: list[str]


async def discover(arguments: DiscoveryArguments, context: ToolContext) -> DiscoveryResult:
    if context.discover is None:
        raise ToolFailure("unavailable", "Tool discovery is unavailable for this turn.")
    return DiscoveryResult.model_validate(await context.discover(tuple(arguments.capabilities)))


DISCOVER = Tool(
    "request_tools", "Request capabilities",
    "Ask for additional permitted capabilities by tool name or capability, such as arithmetic or programming.",
    DiscoveryArguments, DiscoveryResult, discover,
    limits=ToolLimits(timeout=20),
)


class Review(Contract):
    objective: Annotated[str, Field(min_length=1, max_length=500)]
    excerpt: Annotated[str, Field(min_length=1, max_length=2200)]


class Assessment(Contract):
    assessment: str


async def review(args, context):
    callback = context.state.get("review")
    if not callback:
        raise ToolFailure("unavailable", "The review budget is unavailable.")
    return Assessment(assessment=await callback(args))


REVIEW = Tool("review_excerpt", "Independent review",
              "Ask a separate read-only model turn to critique a supplied excerpt against one objective.",
              Review, Assessment, review, permission="specialist", activity="Reviewing excerpt",
              hint=re.compile(r"\b(independent review|second opinion|delegate|specialist)\b",re.I),
              limits=ToolLimits(timeout=45, argument_bytes=12000, result_bytes=6000))


REGISTRY = ToolRegistry((CALCULATOR, CONVERTER, CLOCK, JSON_VALIDATOR, PALETTE, PYTHON, WORKSPACE, *FILE_TOOLS, *WEB, REMEMBER, RECALL, REVIEW, DISCOVER))

