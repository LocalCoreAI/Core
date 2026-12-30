import json
from pathlib import Path

from benchmarks.run import count_total, grade, pareto_frontier, select_cases, summarize


def test_barnum_suite_has_regressions_and_disjoint_holdout():
    suite = json.loads((Path(__file__).resolve().parents[1] / "benchmarks/barnum-v1.json").read_text())
    development = select_cases(suite, [], "development")
    holdout = select_cases(suite, [], "holdout")
    assert len(suite) == 50
    assert {case["id"] for case in development}.isdisjoint(case["id"] for case in holdout)
    assert {"hello", "windows-circle", "outage", "bayes-boxes", "banana-essay"} <= {
        case["id"] for case in development
    }
    assert len({case["category"] for case in holdout}) == 7


def test_all_attempts_count_and_missing_provider_usage_is_unknown():
    seen = {"metrics": {"output_tokens": {"value": 40, "source": "backend"}}}
    retry = {"metrics": {"output_tokens": {"value": 63, "source": "backend"}}}
    assert count_total([seen, retry], "output_tokens") == 103
    assert count_total([seen, {"metrics": {}}], "output_tokens") is None
    assert count_total([{"dispatched": False, "metrics": {}}], "output_tokens") == 0


def test_manual_grades_are_separate_from_completion_and_truncations_still_cost():
    first = {"profile": "a", "case": "one", "repeat": 1, "correct": None, "natural_completion": True,
             "truncation_phase": None, "total_generated_tokens": 24, "wall_ms": 500, "attempts": []}
    second = first | {"case": "two", "correct": True, "natural_completion": False,
                      "truncation_phase": "answer", "total_generated_tokens": 100}
    rows = [first, second]
    assert summarize(rows)["a"]["tokens_per_success"] is None
    stats = summarize(rows, {"a/one/1": True})
    assert stats["a"]["tokens_per_success"] == 124
    assert stats["a"]["accuracy_on_graded"] == 1
    assert stats["a"]["completion_rate"] == 0.5
    assert pareto_frontier(stats | {"costlier": stats["a"] | {"tokens_per_success": 125}}) == ["a"]


def test_behavior_rules_tell_right_from_wrong_and_test_the_shipped_instruction():
    from backend.core_agent import PROMPT
    from benchmarks import behavior
    assert behavior.validate() == 0
    assert behavior.PROMISE in PROMPT


def test_structured_and_schedule_grades_validate_types_and_capacity():
    assert grade('{"count": 1}', {"expected_json": {"count": 1}})
    assert not grade('{"count": true}', {"expected_json": {"count": 1}})
    suite = json.loads((Path(__file__).resolve().parents[1] / "benchmarks/audit-v1.json").read_text())
    scheduling = next(case for case in suite if case["id"] == "dependencies")
    witness = {"makespan": 11, "start": {"A": 0, "B": 0, "C": 3, "D": 2, "E": 7, "F": 5, "G": 9},
               "machine": {"A": 1, "B": 2, "C": 1, "D": 2, "E": 1, "F": 2, "G": 1}}
    assert grade(json.dumps(witness), scheduling)
    witness["machine"]["C"] = 2
    assert not grade(json.dumps(witness), scheduling)
