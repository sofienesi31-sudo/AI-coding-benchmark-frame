"""End-to-end evaluation through the sandbox: known-bug detection and ranking."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from aicb.dataset.schema import FLAWED_KINDS, CandidateKind, CompiledDataset, CompiledTask
from aicb.engine.evaluator import evaluate_candidate, evaluate_task
from aicb.sandbox.executors import DockerExecutor
from aicb.scoring.scorer import score_task

pytestmark = pytest.mark.docker


def _check_candidates(task: CompiledTask, executor: DockerExecutor) -> list[str]:
    """Same acceptance rule as `aicb dataset verify`."""
    problems = []
    for cand in task.candidates:
        ev = evaluate_candidate(task, cand.code, cand.key, executor, run_static=False, run_perf=False)
        failing = [t for t in ev.tests if t.status != "passed"]
        if cand.kind in FLAWED_KINDS:
            ok = bool(failing)
        elif cand.kind == CandidateKind.INEFFICIENT:
            ok = all(t.status == "timeout" for t in failing)
        else:
            ok = not failing
        if not ok:
            problems.append(f"{task.id}/{cand.key} ({cand.kind}): {[(t.test_id, t.status) for t in failing[:3]]}")
    return problems


def _one_task_per_category(compiled: CompiledDataset) -> list[CompiledTask]:
    seen: dict[str, CompiledTask] = {}
    for t in compiled.tasks:
        seen.setdefault(t.category, t)
    return list(seen.values())


def test_known_bugs_detected_in_each_category(compiled: CompiledDataset, docker_executor: DockerExecutor) -> None:
    tasks = _one_task_per_category(compiled)
    assert len(tasks) == 5
    with ThreadPoolExecutor(max_workers=4) as pool:
        problems = [p for ps in pool.map(lambda t: _check_candidates(t, docker_executor), tasks) for p in ps]
    assert not problems, "\n".join(problems)


@pytest.mark.slow
def test_known_bugs_detected_in_full_dataset(compiled: CompiledDataset, docker_executor: DockerExecutor) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        problems = [p for ps in pool.map(lambda t: _check_candidates(t, docker_executor), compiled.tasks) for p in ps]
    assert not problems, "\n".join(problems)


def test_ranking_and_performance_on_two_sum(
    tasks_by_id: dict[str, CompiledTask], docker_executor: DockerExecutor
) -> None:
    task = tasks_by_id["TASK-001"]
    candidates = [(c.key, c.code) for c in task.candidates]
    candidates.append(("syntax-error", "def two_sum(nums, target)\n    return []\n"))
    candidates.append(("wrong-name", "def twosum(nums, target):\n    return []\n"))
    reference, results = evaluate_task(
        task, candidates, docker_executor, run_static=False, perf_sizes=[100, 1000, 10000]
    )
    assert reference is not None and reference.performance is not None
    ranked = score_task(task, reference, results)
    tiers = {r.candidate_key: r.tier for r in ranked}
    kinds = {c.key: c.kind for c in task.candidates}
    for key, kind in kinds.items():
        if kind in FLAWED_KINDS:
            assert tiers[key] != "all_passed", key
        elif kind == CandidateKind.CORRECT:
            assert tiers[key] == "all_passed", key
    assert tiers["syntax-error"] == "critical_failure"
    assert tiers["wrong-name"] == "critical_failure"
    # Every all-passed candidate ranks above every critical failure.
    order = [r.tier for r in ranked]
    assert order.index("critical_failure") > max(i for i, t in enumerate(order) if t == "all_passed")

    by_key = {r.candidate_key: r for r in ranked}
    correct = next(k for k, v in kinds.items() if v == CandidateKind.CORRECT)
    slow = next((k for k, v in kinds.items() if v == CandidateKind.INEFFICIENT), None)
    if slow is not None:
        fast_perf = by_key[correct].evaluation.performance
        slow_perf = by_key[slow].evaluation.performance
        assert fast_perf and slow_perf and fast_perf.growth and slow_perf.growth
        assert slow_perf.growth["exponent"] > fast_perf.growth["exponent"] + 0.5
        assert (by_key[slow].components["performance"].score or 0) < (
            by_key[correct].components["performance"].score or 0
        )
        assert all(p.output_verified for p in fast_perf.points if p.status == "ok")
