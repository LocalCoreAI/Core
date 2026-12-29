import asyncio

import pytest

from backend.contracts import AppError, Generate, Message, Model, ProviderConfig, Settings
from backend.harness import prepare
from backend.providers import PolyStrataProvider, usage_metrics
from backend.store import Store, now


class Counter(PolyStrataProvider):
    def __init__(self, fixed=None):
        super().__init__(None, ProviderConfig())
        self.fixed = fixed

    async def count_with_tools(self, messages, settings, tools):
        return await self.count_prompt(messages, settings)

    async def count_prompt(self, messages, settings):
        return self.fixed if self.fixed is not None else sum(len(item.content) + 8 for item in messages)


def message(key, content, role="user", **kwargs):
    return Message(id=key, content=content, role=role, created_at=now(), **kwargs)


def plan(provider, history, **overrides):
    model = Model(id="qwen4", context=8192, capabilities=provider._capabilities("qwen4"))
    return asyncio.run(prepare(provider, model, history, Settings(max_tokens=32768, **overrides)))


def test_8192_context_exhaustion_leaves_room_for_proof_and_answer():
    task = message("current", "Schedule jobs on two machines with dependencies, capacity and deadlines. Prove the minimum makespan.")
    prepared = plan(Counter(3257), [task], optimization="speed", verification="off")
    context = prepared.context
    assert context.optimization_route == "constrained_optimization"
    assert context.effective_reasoning == "high"
    assert 256 < context.effective_reasoning_budget < 3700
    assert context.answer_reserve_tokens >= 1900
    assert context.prompt_tokens.value + context.effective_max_tokens + context.reserved_template_tokens == 8192
    assert (context.effective_reasoning_budget + context.answer_reserve_tokens +
            context.reasoning_transition_tokens <= context.effective_max_tokens)
    assert context.provider_parameters["max_output_tokens"] == context.effective_max_tokens
    assert context.provider_parameters["reasoning_budget_tokens"] == context.effective_reasoning_budget
    assert prepared.messages[-1].content.endswith("]\n" + task.content)


def test_recent_history_preserves_opening_instructions_latest_exchange_and_request():
    history = [message("opening", "Use UTC and preserve ID A-123."), message("ack", "Confirmed.", "assistant"),
               message("old-request", "x" * 7400), message("old-answer", "y" * 800, "assistant"),
               message("prior", "Use the exact ID from this exchange."),
               message("prior-answer", "The ID is MAL-414.", "assistant", reasoning="private trail"),
               message("current", "Which ID is relevant now?")]
    prepared = plan(Counter(), history, context_policy="recent", system_prompt="Keep the original IDs.")
    assert prepared.context.omitted_message_ids == ["old-request", "old-answer"]
    assert prepared.context.estimated_tokens_saved >= 8200
    assert prepared.context.included_message_ids == ["opening", "ack", "prior", "prior-answer", "current"]
    assert "private trail" not in str(prepared.messages)
    with pytest.raises(AppError, match="required prompt does not fit"):
        plan(Counter(), history)
    with pytest.raises(AppError, match="required prompt does not fit"):
        plan(Counter(), [message("oversized", "z" * 9000)], context_policy="recent")


def test_continuation_keeps_the_partial_answer_and_checks_terminal_reason(tmp_path):
    store = Store(tmp_path / "continue.sqlite3")
    provider = ProviderConfig()
    store.initialize(provider)
    conversation = store.create().id
    settings = Settings()
    history = store.plan(conversation, Generate(content="List five examples."))
    assistant = store.begin(conversation, history, plan(Counter(), history).context, settings, provider)
    with pytest.raises(AppError, match="token limit"):
        store.plan(conversation, Generate(mode="continue"))
    assistant.status, assistant.finish_reason, assistant.content = "complete", "length", "1. Example one"
    store.save_message(conversation, assistant)
    continued = store.plan(conversation, Generate(mode="continue"))
    assert continued[-2].content == "1. Example one"
    assert continued[-1].role == "user" and "without repeating" in continued[-1].content
    assert len(store.conversation(conversation).messages) == 2


def test_continuation_can_use_the_tail_of_a_partial_answer_without_changing_the_request():
    provider = Counter()
    model = Model(id="qwen4", context=8192, capabilities=provider._capabilities("qwen4"))
    history = [message("original", "p" * 3600),
               message("partial", "x" * 4800 + "Last verified item 14.", "assistant", finish_reason="length"),
               message("continue", "Continue the previous answer.")]
    prepared = asyncio.run(prepare(provider, model, history, Settings(core_prompt=False, verification="off"), continuation=True))
    assert prepared.context.excerpted_message_id == "partial"
    assert prepared.context.estimated_tokens_saved > 0
    assert prepared.messages[0].content == history[0].content
    assert prepared.messages[-2].content.endswith("Last verified item 14.")
    assert prepared.messages[-1].content == history[-1].content
    assert len(history[-2].content) == 4822


def test_draft_acceptance_uses_compatible_counters_and_leaves_answer_tokens_unavailable():
    metrics = usage_metrics({"output_tokens": 10, "output_tokens_details": {"reasoning_tokens": 7}},
                            {"draft_n": 8, "draft_n_accepted": 6})
    assert metrics["draft_acceptance_percent"].value == 75
    assert metrics["draft_acceptance_percent"].source == "derived"
    assert "answer_tokens" not in metrics
    bad = usage_metrics({"output_tokens_details": 8}, {"draft_n": 2, "draft_n_accepted": 8})
    assert "draft_acceptance_percent" not in bad and "accepted_draft_tokens" not in bad
