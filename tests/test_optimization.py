import asyncio

from backend.contracts import Capabilities, Message, Model, ProviderConfig, Settings
from backend.harness import prepare
from backend.optimization import classify, optimize
from backend.providers import PolyStrataProvider
from backend.store import now


QWEN = Capabilities(reasoning=("default", "instant", "low", "high"), reasoning_budget=True)
MULTIPART = "Compute the probability:\n1. Find the base rate.\n2. Derive the posterior probability."


def test_fast_routes_require_positive_evidence_and_respect_thread_context():
    assert classify("Hello!", is_followup=False).route == "greeting"
    assert classify("Hello! How do I prove this inequality?", is_followup=False).route == "default"
    assert classify("What is 12 times 34? Return only the integer.", is_followup=False).effort == "instant"
    assert classify("If A then B. Is B forced? Return only yes or no.", is_followup=False).effort is None
    assert classify("Reverse the order of these words. Return them separated only by commas.", is_followup=False).effort == "instant"
    assert classify("Give one text I can send about a delay.", is_followup=False).route == "short_reply"
    assert classify("Write a Python script that draws a circle.", is_followup=False).route == "simple_code"
    assert classify("Write a Python script with thread-safe caching.", is_followup=False).route == "default"
    assert classify("Write a short essay about ripe bananas.", is_followup=False).route == "creative"
    assert classify("Write a short essay about ripe bananas.", is_followup=True).route == "default"


def test_manual_and_unavailable_controls_survive_speed_mode():
    custom = Settings(optimization="speed", reasoning="high", verbosity="detailed", reasoning_budget_tokens=450)
    plan = optimize(custom, QWEN, MULTIPART, is_followup=False)
    assert plan.settings == custom
    assert plan.route == "structured_reasoning"
    assert plan.guidance == ""
    basic = Settings(optimization="speed")
    assert optimize(basic, Capabilities(), "Hello", is_followup=False).settings == basic
    assert optimize(basic, QWEN, "Hello", is_followup=True).settings == basic


def test_ablation_and_context_aware_writing_preserve_manual_policy():
    settings = Settings(optimization="speed", speed_disabled=("thinking_budget",))
    plan = optimize(settings, QWEN, MULTIPART, is_followup=False)
    assert plan.settings.reasoning == "high"
    assert plan.settings.reasoning_budget_tokens is None
    assert plan.components == ("effort", "guidance")
    followup = {"is_followup": True, "previous_user": "Write an essay arguing that open standards help cities."}
    plan = optimize(settings, QWEN, "write a counter essay", **followup)
    assert plan.route == "creative"
    assert plan.settings.reasoning == "default"
    assert plan.components == ("followup", "guidance")
    plan = optimize(Settings(), QWEN, "write a counter essay", **followup)
    assert plan.route is None and not plan.components


def test_preflight_uses_effective_effort_and_reports_context_and_policy_reductions():
    async def check():
        provider = PolyStrataProvider(None, ProviderConfig())
        async def count(_messages, settings):
            assert settings.reasoning == "high"
            return 650
        provider.count_prompt = count
        model = Model(id="qwen4", context=1024, capabilities=QWEN)
        history = [Message(id="message", role="user", content=MULTIPART, created_at=now())]
        plan = await prepare(provider, model, history, Settings(optimization="speed", max_tokens=4096))
        assert plan.context.optimization_route == "structured_reasoning"
        assert plan.context.effective_reasoning == "high"
        assert plan.context.requested_max_tokens == 4096
        assert plan.context.effective_max_tokens == 350
        assert plan.context.provider_parameters["reasoning_budget_tokens"] == 143
        assert plan.context.answer_reserve_tokens == 175
        assert plan.messages[0].role == "system"
        assert plan.messages[1].content == MULTIPART

    asyncio.run(check())
