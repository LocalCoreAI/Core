"""Run a synthetic scheduling prompt near the original 3,257-token preflight size."""
import argparse
import asyncio
import json
from pathlib import Path

from backend.contracts import ProviderConfig, Settings
from benchmarks.run import read_json, run


async def benchmark(output):
    suite = read_json(Path(__file__).with_name("audit-v1.json"))
    scheduling = next(case for case in suite if case["id"] == "dependencies")
    prompt = (
        "Synthetic archive padding, irrelevant to the scheduling request below.\n"
        + " oak ash fir birch elm cedar pine spruce walnut beech" * 224
        + "\nEnd of archive. Complete this request:\n" + scheduling["turns"][0]
    )
    case = scheduling | {"id": "8k-dependencies", "turns": [prompt], "max_tokens": 32768}
    baseline = dict(max_tokens=32768, seed=1425, verification="off")
    profiles = {
        "low-256": Settings(**baseline, reasoning="low", reasoning_budget_tokens=256),
        "adaptive": Settings(**baseline, optimization="speed"),
    }
    with output.open("x", encoding="utf-8", buffering=1) as journal:
        await run([case], profiles, ProviderConfig(), 1, 21, {"fixture": "synthetic 8K context regression"},
                  lambda row: journal.write(json.dumps(row, ensure_ascii=False) + "\n"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    asyncio.run(benchmark(parser.parse_args().output))
