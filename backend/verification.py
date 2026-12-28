"""Bounded execution-based checks with explicit test provenance."""
from collections.abc import Awaitable, Callable
from hashlib import sha256
from time import monotonic

from .contracts import VerificationReport
from .tool_registry import ToolContext, ToolFailure

Verifier = Callable[[str, str, dict[str, str]], Awaitable[tuple[bool, str]]]


def candidate_digest(candidate: str) -> str:
    return sha256(candidate.rstrip().encode()).hexdigest()


class VerificationRegistry:
    def __init__(self, methods: dict[str, Verifier]):
        self.methods = methods

    async def check(self, method: str, context: ToolContext, candidate: str, model_tests: str | None,
                    files: dict[str, str]) -> VerificationReport | None:
        if not context.settings.auto_verify:
            return None
        tests = context.trusted_tests or model_tests
        provenance = "user" if context.trusted_tests else "model" if model_tests else "none"
        report = VerificationReport(
            status="untested", method=method, provenance=provenance,
            candidate_sha256=candidate_digest(candidate), candidate=candidate,
            attempt=context.verification_attempts,
            detail="No executable tests supplied for this candidate.",
        )
        context.verification = report
        if not tests:
            return report
        if context.verification_attempts >= context.settings.agent.verification_attempts:
            report.detail = "The verification attempt budget is exhausted."
            return report
        context.verification_attempts += 1
        report.attempt = context.verification_attempts
        started = monotonic()
        try:
            ok, report.detail = await self.methods[method](candidate, tests, files)
            report.status = ("verified" if provenance == "user" else "partially_verified") if ok else "failed"
        except ToolFailure as error:
            report.detail = str(error)
        finally:
            report.duration_ms = round((monotonic() - started) * 1000, 3)
        return report

