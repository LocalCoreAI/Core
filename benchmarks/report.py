"""Build an aggregate-only, reproducible markdown comparison of completed trials."""
import json
from statistics import median
from pathlib import Path

paired=json.loads(Path("docs/challenge-paired-regraded.json").read_text())["rows"]
checked=json.loads(Path("docs/challenge-checked-regraded.json").read_text())["rows"]
records=[r for r in json.loads(Path("docs/bundle-live.json").read_text())["rows"] if r["suite"]=="records"]
assert len(paired)==24 and len(checked)==4 and len(records)==4
parts=["""# Stock Qwen4 and Core on the local RX 9070 XT

The private Windows HIP engine is PolyStrata v0.2.20-poly.15, using the existing Qwen4-35B-A3B UD-IQ4_XS shards and MTP at 32K. This is a small local comparison. It does not estimate a general speedup or general coding accuracy.

## Matched attempts

The model sees the same task in both arms. Stock streams directly. Core can route to local tools and use execution diagnostics for repair. No derivative or second model participates. Each pair uses the same instant effort, temperature 0.2, top-p 0.95, seed 728 or 729 and a four-minute deadline. Limits are 6,400 output tokens for the game, 2,400 for interval subtraction and 512 otherwise. The second pass reverses arm order. Fresh temporary chats do not reset engine caches. Background load, memory pressure, cold prefixes and warm cache affect timing. Development checks on this PC overlapped some intervals.

Each success requires a completed response and a correct answer. For tool sequencing the assisted arm must also record two successful tool calls over at least three rounds. The raw arm is graded only on arithmetic. A local calculator route uses zero generation tokens. Time per success includes the cost of failures. A dash means unavailable or no passes. Times are seconds. Medians and ranges cover all attempts including timeouts. Independent retrospective checks are excluded from the original timings.

| Case | Arm | Passed | Median and range | Time per pass | Output tokens per pass |
|---|---|---:|---:|---:|---:|"""]
def line(case,arm,rows):
    elapsed=[r["elapsed_ms"]/1000 for r in rows]
    passed=sum(r["success"] for r in rows)
    cost=f"{sum(elapsed)/passed:.2f}" if passed else "—"
    tokens=f"{sum(r['output_tokens'] for r in rows)/passed:.0f}" if passed and all("output_tokens" in r for r in rows) else "—"
    parts.append(f"| {case} | {arm} | {passed}/{len(rows)} | {median(elapsed):.2f} ({min(elapsed):.2f}–{max(elapsed):.2f}) | {cost} | {tokens} |")
for case in ("orchard","intervals","math","format","retrieval","tools","All"):
    for arm in ("stock","core"):
        line(case,arm,[r for r in paired if (case=="All" or r["case"]==case) and r["arm"]==arm])
parts.append("""
## Follow-up coding checks

The original game tests missed an implementation that displayed a menu but never moved during play. The regrade uses the same WASI guest for both arms, checking the actual script entry, movement and pause through scripted input, logic, collisions, power-ups and high scores. Score reload uses separate guests. The interval oracle accepts any iterable of tuple gaps. The first table uses these regraded results. Original verification labels are retained only for audit. A temporary directory error is a failure on this execution target, not proof of a defect on native Python.

The next table uses a separate engine launch from the packaged runtime. Core now receives source lines from failing assertions and the stronger acceptance checks during generation. Limits, prompts and seeds are unchanged. Only the two affected assisted tasks were repeated. Do not pool these rows with the matched attempts.

| Case | Arm | Passed | Median and range | Time per pass | Output tokens per pass |
|---|---|---:|---:|---:|---:|""")
for case in ("orchard","intervals"):
    line(case,"assisted follow-up",[r for r in checked if r["case"]==case])
parts.append("""
## Synthetic dispatch records

Each trial asks for two separate receipt codes from different parts of the same generated ledger. The second request includes the first answer. A pass requires both exact codes. Inputs below are provider-reported and can differ from the preflight count. Cache hits do not establish correctness.

| Target | Trial | Passed | Input tokens by turn | Cached tokens by turn | Total seconds |
|---|---:|---|---|---|---:|""")
for row in sorted(records,key=lambda r:(r["target"],r["trial"])):
    def pair(field):
        return " / ".join(str(t.get(field,"—")) for t in row.get("turns",[])) or "—"
    parts.append(f"| {row['target']} | {row['trial']} | {row['success']} | {pair('input_tokens')} | {pair('cached_tokens')} | {row['elapsed_ms']/1000:.2f} |")
parts.append("""
See PROGRESS.md for the engine comparison and the earlier interrupted 17/24 attempt. Reported VRAM and host memory are samples. Power, energy and peak memory are unavailable. Some timed-out generations have no token usage. No extrapolation is made for missing counters. The exported benchmark directories include private raw evidence and must stay local.

To reproduce in a fresh development checkout, prepare isolation and the qualified model installation, then run benchmarks.challenge --paired as a Python module. Run benchmarks/bundle_live.py with the packaged Python interpreter in isolated mode. Regrade challenge-paired and challenge-checked using benchmarks.recheck and generate this summary with benchmarks.report. The strengthened checks are now part of the product, so a new run will not recreate the early false positive.
""")
Path("docs/RESULTS.md").write_text("\n".join(parts),encoding="utf8")
