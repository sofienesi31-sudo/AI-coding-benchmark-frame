"""Tiered scoring: a critically failing candidate must never outrank a correct one."""

from __future__ import annotations

import pytest

from aicb.dataset.schema import CompiledTask
from aicb.scoring.scorer import ScoringConfig, classify, score_candidate, score_task
from tests.conftest import make_eval, make_test

CFG = ScoringConfig()


def _all_pass(key: str, n: int = 10) -> object:
    return make_eval(key, [make_test(f"t{i}", critical=i < 2) for i in range(n)])


def test_weights_sum_to_one() -> None:
    assert sum(CFG.weights.values()) == pytest.approx(1.0)


def test_classify_tiers() -> None:
    assert classify(_all_pass("a"), CFG)[0] == "all_passed"  # type: ignore[arg-type]
    crit = make_eval("b", [make_test("t0", "failed", critical=True), make_test("t1")])
    tier, reason = classify(crit, CFG)
    assert tier == "critical_failure" and "t0" in reason
    partial = make_eval("c", [make_test(f"t{i}") for i in range(9)] + [make_test("t9", "failed")])
    assert classify(partial, CFG)[0] == "partial"
    mostly_failing = make_eval("d", [make_test(f"t{i}", "failed") for i in range(8)] + [make_test("ok")])
    assert classify(mostly_failing, CFG)[0] == "critical_failure", "low weighted pass rate is critical"


@pytest.mark.parametrize("status", ["structure_error", "timeout"])
def test_structural_and_job_failures_are_critical(status: str) -> None:
    ev = make_eval("x", [], status=status, detail="boom")
    assert classify(ev, CFG)[0] == "critical_failure"


def test_skipped_execution_is_not_evaluable_and_unscored() -> None:
    ev = make_eval("safe", [make_test("t0", "skipped")], status="skipped", detail="safe mode")
    tier, _, composite, _, used, _ = score_candidate(ev, None, CFG)
    assert tier == "not_evaluable"
    assert composite is None and used == [], "no functional evidence means no composite"


def test_critical_failure_never_outranks_correct_even_with_higher_composite(
    tasks_by_id: dict[str, CompiledTask],
) -> None:
    task = tasks_by_id["TASK-001"]
    # A failing candidate with near-perfect secondary scores vs. a slow but correct one.
    failing = make_eval(
        "fast-but-wrong", [make_test("t0", "failed", critical=True)] + [make_test(f"t{i}") for i in range(1, 30)]
    )
    slow_correct = make_eval("slow-correct", [make_test(f"t{i}") for i in range(30)])
    reviews = {
        "fast-but-wrong": {"n_reviews": 3, "overall_mean": 5.0},
        "slow-correct": {"n_reviews": 3, "overall_mean": 1.5},
    }
    ranked = score_task(task, None, [failing, slow_correct], CFG, reviews)
    assert [r.candidate_key for r in ranked] == ["slow-correct", "fast-but-wrong"]
    assert ranked[1].composite is not None and ranked[0].composite is not None
    assert ranked[1].composite > ranked[0].composite, "test premise: the failing one scores higher"
    assert ranked[1].tier == "critical_failure"


def test_composite_renormalises_over_available_components() -> None:
    ev = _all_pass("a")
    _, _, composite, comps, used, explanation = score_candidate(ev, None, CFG)  # type: ignore[arg-type]
    assert "human_review" not in used and "performance" not in used
    assert comps["human_review"].score is None
    assert composite is not None and 0 <= composite <= 100
    assert any("renormalised" in line for line in explanation)


def test_human_review_component_maps_1_to_5_onto_0_to_100() -> None:
    ev = _all_pass("a")
    low = score_candidate(ev, None, CFG, {"n_reviews": 1, "overall_mean": 1.0})[3]["human_review"].score  # type: ignore[arg-type]
    high = score_candidate(ev, None, CFG, {"n_reviews": 1, "overall_mean": 5.0})[3]["human_review"].score  # type: ignore[arg-type]
    assert (low, high) == (0.0, 100.0)


def test_every_decision_is_explained(tasks_by_id: dict[str, CompiledTask]) -> None:
    ranked = score_task(tasks_by_id["TASK-001"], None, [_all_pass("a"), _all_pass("b")])  # type: ignore[list-item]
    for r in ranked:
        assert r.tier_reason
        assert r.explanation[0].startswith("Tier ")
        assert len(r.explanation) >= 1 + len(r.components)
        assert r.config_version == CFG.version


def test_ranking_is_stable_for_ties(tasks_by_id: dict[str, CompiledTask]) -> None:
    ranked = score_task(tasks_by_id["TASK-001"], None, [_all_pass("first"), _all_pass("second")])  # type: ignore[list-item]
    assert [r.candidate_key for r in ranked] == ["first", "second"]
    assert [r.rank for r in ranked] == [1, 2]
