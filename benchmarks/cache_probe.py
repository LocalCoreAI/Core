"""Measure adjacent Responses prefix reuse on the configured local PolyStrata model."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from time import monotonic

import httpx

from backend.contracts import ProviderConfig
from backend.providers import sse_data
from backend.tools import CALCULATOR


async def run(config: ProviderConfig, journal):
    configured = os.environ.get("WORKBENCH_PROVIDER_URL", ProviderConfig().base_url).rstrip("/")
    key = os.environ.get("WORKBENCH_PROVIDER_API_KEY") if config.base_url == configured else None
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(headers=headers, trust_env=False, follow_redirects=False,
                                 timeout=httpx.Timeout(120, connect=4)) as client:
        response = await client.get(config.base_url + "/models")
        response.raise_for_status()
        model = response.json()["data"][0]["id"]
        system = {"role": "system", "content": "Keep replies short and use the requested exact format."}
        first = {"role": "user", "content": "Reply with exactly BARNUM-CACHE."}
        followup = {"role": "user", "content": "Now reply with exactly BARNUM-FOLLOWUP."}
        prior_answer = {"role": "assistant", "content": "BARNUM-CACHE"}
        baseline = [system, first]
        continuation = [*baseline, prior_answer, followup]
        tool = {"type": "function", "name": CALCULATOR.name, "description": CALCULATOR.description,
                "parameters": CALCULATOR.schema()}
        history = [*baseline, {
            "type": "reasoning", "summary": [],
            "content": [{"type": "reasoning_text", "text": "I can echo the fixed marker in the instruction."}],
        }, prior_answer, followup]
        thinking = {"reasoning": {"effort": "low"}, "reasoning_budget_tokens": 32}
        trials = [
            ("baseline", baseline, {}),
            ("identical-repeat", baseline, {}),
            ("append-with-stable-system", continuation, {}),
            ("append-with-changed-system",
             [system | {"content": "Give exactly the text being requested."}, *continuation[1:]], {}),
            ("tool-schema", baseline, {"tools": [tool], "parallel_tool_calls": False}),
            ("tool-schema-repeat", baseline, {"tools": [tool], "parallel_tool_calls": False}),
            ("tool-schema-changed", baseline, {"tools": [tool | {"description": "Return exact arithmetic."}],
                                               "parallel_tool_calls": False}),
            ("history-final-only", continuation, thinking),
            ("history-with-reasoning", history, thinking | {"chat_template_kwargs": {"preserve_thinking": True}}),
            ("history-with-reasoning-repeat", history,
             thinking | {"chat_template_kwargs": {"preserve_thinking": True}}),
            ("history-with-reasoning-disabled", history,
             thinking | {"chat_template_kwargs": {"preserve_thinking": False}}),
        ]
        for label, items, options in trials:
            body = {
                "model": model, "input": items, "store": False, "stream": True,
                "reasoning": {"effort": "none"}, "temperature": 0, "max_output_tokens": 128,
            } | options
            started = monotonic()
            terminal = None
            first_answer_ms = None
            async with client.stream("POST", config.base_url + "/responses", json=body) as stream:
                stream.raise_for_status()
                async for packet in sse_data(stream):
                    if packet.get("type") == "response.output_text.delta" and first_answer_ms is None:
                        first_answer_ms = round(1000 * (monotonic() - started), 2)
                    if packet.get("type") in ("response.completed", "response.incomplete", "response.failed"):
                        terminal = packet
                        break
            if terminal is None:
                raise RuntimeError(f"{label} did not receive a terminal event.")
            result = terminal.get("response", {})
            row = {"case": label, "request": body, "status": terminal["type"], "usage": result.get("usage"),
                   "timings": terminal.get("timings"), "first_answer_ms": first_answer_ms,
                   "wall_ms": round(1000 * (monotonic() - started), 2)}
            journal.write(json.dumps(row) + "\n")
            journal.flush()
            print(label, row["usage"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default=os.environ.get("WORKBENCH_PROVIDER_URL", ProviderConfig().base_url))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with args.out.open("x", encoding="utf-8") as journal:
        asyncio.run(run(ProviderConfig(base_url=args.endpoint), journal))


if __name__ == "__main__":
    main()
