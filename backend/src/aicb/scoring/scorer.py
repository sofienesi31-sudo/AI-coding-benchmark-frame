"""Tiered, explainable scoring of candidate evaluations.

Design (see METHODOLOGY.md for the full rationale):

* Evidence types stay separate. Each **component** (correctness, performance, memory,
  static quality, coverage, human review) is scored on its own 0-100 scale, or is
  ``None`` when there is no evidence for it. Missing evidence is never treated as 0
  or as 100.
* Candidates are first placed in a **tier** decided by functional evidence only:

  1. ``all_passed``        every test passed
  2. ``partial``           only non-critical tests failed
  3. ``critical_failure``  a critical test failed, the candidate did not load, or
                           fewer than half the weighted tests passed
  4. ``not_evaluable``     no functional evidence (safe mode, sandbox error)

  The composite score only orders candidates **within** a tier, so a candidate with a
  critical failure can never outrank one that passed every test, however fast or
  well-styled it is.
* The composite is a weighted mean over the components that have evidence; weights are
  renormalised and the components used are recorded.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, Field

from aicb.dataset.schema import CompiledTask
from aicb.engine.evaluator import CandidateEvaluation

Tier = Literal["all_passed", "partial", "critical_failure", "not_evaluable"]
TIER_ORDER: dict[str, int] = {"all_passed": 0, "partial": 1, "critical_failure": 2, "not_evaluable": 3}

COMPONENTS = ("correctness", "performance", "memory", "static_quality", "coverage", "human_review")


class ScoringConfig(BaseModel):
    """Weights and thresholds. Every value is reported alongside the scores it produced."""

    weights: dict[str, float] = Field(
        default_factory=lambda: {
            "correctness": 0.45,
            "performance": 0.15,
            "memory": 0.05,
            "static_quality": 0.10,
            "coverage": 0.05,
            "human_review": 0.20,
        }
    )
    critical_test_weight: float = 2.0
    min_weighted_pass_rate: float = 0.5
    # Performance / memory: ratio to the reference at the same size.
    time_ratio_free: float = 1.25
    memory_ratio_free: float = 1.5
    # Static quality deductions per finding.
    static_deductions: dict[str, float] = Field(
        default_factory=lambda: {
            "error": 15.0,
            "warning": 5.0,
            "style": 1.0,
            "info": 0.0,
            "high": 20.0,
            "medium": 10.0,
            "low": 3.0,
        }
    )
    complexity_threshold: int = 10
    complexity_penalty_per_point: float = 3.0
    version: str = "1.0"


class ComponentScore(BaseModel):
    score: float | None
    weight: float
    evidence: dict[str, Any] = Field(default_factory=dict)
    note: str | None = None


class ScoredCandidate(BaseModel):
    rank: int
    candidate_key: str
    tier: Tier
    tier_reason: str
    composite: float | None
    components: dict[str, ComponentScore]
    components_used: list[str]
    explanation: list[str]
    config_version: str
    evaluation: CandidateEvaluation


# ---------------------------------------------------------------------------- tiers


def _weighted_pass_rate(ev: CandidateEvaluation, cfg: ScoringConfig) -> float | None:
    tests = [t for t in ev.tests if t.status != "skipped"]
    if not tests:
        return None
    total = sum(cfg.critical_test_weight if t.critical else 1.0 for t in tests)
    passed = sum(cfg.critical_test_weight if t.critical else 1.0 for t in tests if t.status == "passed")
    return passed / total


def classify(ev: CandidateEvaluation, cfg: ScoringConfig) -> tuple[Tier, str]:
    # Failures attributable to the candidate are checked first: they are critical no
    # matter how the per-test records were filled in.
    if ev.status == "structure_error":
        return "critical_failure", f"structure check failed: {ev.detail}"
    if ev.status == "timeout":
        return "critical_failure", "the whole sandbox job exceeded its wall-clock budget"
    if ev.status in ("skipped", "sandbox_error") or not ev.tests or all(t.status == "skipped" for t in ev.tests):
        return "not_evaluable", f"no functional evidence ({ev.status}: {ev.detail or 'execution skipped'})"
    failed = [t for t in ev.tests if t.status != "passed"]
    if not failed:
        return "all_passed", f"all {len(ev.tests)} tests passed"
    critical = [t for t in failed if t.critical]
    if critical:
        names = ", ".join(t.test_id for t in critical[:5])
        more = f" (+{len(critical) - 5} more)" if len(critical) > 5 else ""
        return "critical_failure", f"{len(critical)} critical test(s) failed: {names}{more}"
    rate = _weighted_pass_rate(ev, cfg) or 0.0
    if rate < cfg.min_weighted_pass_rate:
        return "critical_failure", f"weighted pass rate {rate:.0%} is below {cfg.min_weighted_pass_rate:.0%}"
    return "partial", f"{len(failed)} non-critical test(s) failed"


# ----------------------------------------------------------------------- components


def _ratio_score(ratio: float, free: float) -> float:
    """100 up to ``free``; then -50 points per factor of 10; 0 at 100x ``free``."""
    if ratio <= free:
        return 100.0
    return max(0.0, 100.0 * (1.0 - math.log10(ratio / free) / 2.0))


def _correctness(ev: CandidateEvaluation, cfg: ScoringConfig) -> ComponentScore:
    rate = _weighted_pass_rate(ev, cfg)
    c = ev.counts
    return ComponentScore(
        score=None if rate is None else round(100.0 * rate, 2),
        weight=cfg.weights["correctness"],
        evidence={
            "passed": c.get("passed", 0),
            "total": c.get("total", 0),
            "public": f"{c.get('public_passed', 0)}/{c.get('public_total', 0)}",
            "hidden": f"{c.get('hidden_passed', 0)}/{c.get('hidden_total', 0)}",
            "critical_failed": c.get("critical_failed", 0),
            "critical_test_weight": cfg.critical_test_weight,
        },
        note=None if rate is not None else "no executed tests",
    )


def _relative(
    ev: CandidateEvaluation,
    ref: CandidateEvaluation | None,
    cfg: ScoringConfig,
    kind: str,
) -> ComponentScore:
    weight = cfg.weights["performance" if kind == "time" else "memory"]
    if ev.performance is None or not ev.performance.points:
        return ComponentScore(score=None, weight=weight, note="no performance workloads were run")
    if ref is None or ref.performance is None:
        return ComponentScore(score=None, weight=weight, note="no reference baseline in this run")
    if any(p.output_verified is False for p in ev.performance.points):
        return ComponentScore(
            score=None,
            weight=weight,
            note="outputs differ from the reference on a workload; timings are not comparable",
        )
    ref_points = {p.size: p for p in ref.performance.points if p.status == "ok"}
    per_size: list[dict[str, Any]] = []
    for idx, point in enumerate(sorted(ev.performance.points, key=lambda p: p.size), start=1):
        ref_point = ref_points.get(point.size)
        if ref_point is None:
            continue
        if kind == "time":
            ref_val = ref_point.stats.get("median_ms")
            if not ref_val or ref_point.stats.get("below_resolution"):
                continue
            val = point.stats.get("median_ms") if point.status == "ok" else None
            free = cfg.time_ratio_free
        else:
            ref_val = ref_point.peak_memory_bytes
            if not ref_val:
                continue
            val = point.peak_memory_bytes if point.status == "ok" else None
            free = cfg.memory_ratio_free
        if val is None:
            per_size.append(
                {
                    "size": point.size,
                    "ratio": None,
                    "score": 0.0,
                    "weight": idx,
                    "note": f"candidate {point.status} where the reference completed",
                }
            )
        else:
            ratio = float(val) / float(ref_val)
            per_size.append(
                {
                    "size": point.size,
                    "ratio": round(ratio, 3),
                    "score": round(_ratio_score(ratio, free), 2),
                    "weight": idx,
                }
            )
    if not per_size:
        return ComponentScore(score=None, weight=weight, note="no size with a reliable reference measurement")
    total_w = float(sum(int(p["weight"]) for p in per_size))
    score = sum(float(p["score"]) * int(p["weight"]) for p in per_size) / total_w
    growth = ev.performance.growth if kind == "time" else ev.performance.memory_growth
    ref_growth = ref.performance.growth if kind == "time" else ref.performance.memory_growth
    return ComponentScore(
        score=round(score, 2),
        weight=weight,
        evidence={
            "per_size": per_size,
            "free_ratio": free,
            "growth_exponent": growth.get("exponent") if growth else None,
            "reference_growth_exponent": ref_growth.get("exponent") if ref_growth else None,
            "weighting": "larger sizes weigh more (weight = size index)",
        },
    )


def _static(ev: CandidateEvaluation, cfg: ScoringConfig) -> ComponentScore:
    ran = [t for t, info in ev.static.tools.items() if info.get("status") == "ok"]
    if not ran:
        return ComponentScore(score=None, weight=cfg.weights["static_quality"], note="no static analysis tool ran")
    deductions: dict[str, float] = {}
    for f in ev.static.findings:
        if f.tool == "radon":
            continue  # complexity is scored from the metric below, not double-counted
        key = f"{f.tool}:{f.severity}"
        deductions[key] = deductions.get(key, 0.0) + cfg.static_deductions.get(f.severity, 0.0)
    max_cc = (ev.static.metrics.get("cyclomatic") or {}).get("max", 0) or 0
    cc_pen = max(0, max_cc - cfg.complexity_threshold) * cfg.complexity_penalty_per_point
    if cc_pen:
        deductions["radon:complexity"] = cc_pen
    score = max(0.0, 100.0 - sum(deductions.values()))
    return ComponentScore(
        score=round(score, 2),
        weight=cfg.weights["static_quality"],
        evidence={
            "deductions": deductions,
            "tools": ran,
            "max_cyclomatic": max_cc,
            "maintainability_index": ev.static.metrics.get("maintainability_index"),
        },
        note="Style findings lower this component only; they never count as functional failures.",
    )


def _coverage(ev: CandidateEvaluation, cfg: ScoringConfig) -> ComponentScore:
    if not ev.coverage:
        return ComponentScore(score=None, weight=cfg.weights["coverage"], note="no coverage data")
    return ComponentScore(
        score=round(100.0 * ev.coverage["ratio"], 2),
        weight=cfg.weights["coverage"],
        evidence={k: ev.coverage[k] for k in ("executed_lines", "executable_lines", "missed_lines")},
        note="Line coverage of the candidate by the test suite; unexecuted lines are untested or dead code.",
    )


def _human(review_summary: dict[str, Any] | None, cfg: ScoringConfig) -> ComponentScore:
    if not review_summary or not review_summary.get("n_reviews"):
        return ComponentScore(score=None, weight=cfg.weights["human_review"], note="no human reviews yet")
    mean = float(review_summary["overall_mean"])
    return ComponentScore(
        score=round((mean - 1.0) / 4.0 * 100.0, 2),
        weight=cfg.weights["human_review"],
        evidence={
            "n_reviews": review_summary["n_reviews"],
            "overall_mean_1_to_5": round(mean, 3),
            "per_criterion": review_summary.get("per_criterion", {}),
        },
    )


# ---------------------------------------------------------------------------- entry


def score_candidate(
    ev: CandidateEvaluation,
    reference: CandidateEvaluation | None,
    cfg: ScoringConfig,
    review_summary: dict[str, Any] | None = None,
) -> tuple[Tier, str, float | None, dict[str, ComponentScore], list[str], list[str]]:
    tier, reason = classify(ev, cfg)
    components = {
        "correctness": _correctness(ev, cfg),
        "performance": _relative(ev, reference, cfg, "time"),
        "memory": _relative(ev, reference, cfg, "memory"),
        "static_quality": _static(ev, cfg),
        "coverage": _coverage(ev, cfg),
        "human_review": _human(review_summary, cfg),
    }
    if tier == "not_evaluable":
        # Without functional evidence nothing else is meaningful as a ranking signal.
        used: list[str] = []
        composite = None
    else:
        scored = {k: (c.score, c.weight) for k, c in components.items() if c.score is not None and c.weight > 0}
        used = list(scored)
        total_w = sum(w for _, w in scored.values())
        composite = round(sum(s * w for s, w in scored.values()) / total_w, 2) if total_w else None
    explanation = [f"Tier {tier}: {reason}."]
    for name, comp in components.items():
        if comp.score is None:
            explanation.append(f"{name}: no score ({comp.note}).")
        else:
            explanation.append(f"{name}: {comp.score:.1f}/100 (weight {comp.weight}).")
    missing = [k for k in COMPONENTS if k not in used]
    if composite is not None and missing:
        explanation.append(f"Composite renormalised over {', '.join(used)}; missing: {', '.join(missing)}.")
    return tier, reason, composite, components, used, explanation


def score_task(
    task: CompiledTask,
    reference: CandidateEvaluation | None,
    results: list[CandidateEvaluation],
    cfg: ScoringConfig | None = None,
    review_summaries: dict[str, dict[str, Any]] | None = None,
) -> list[ScoredCandidate]:
    """Score and rank candidates of one task. Ties keep input order (stable sort)."""
    cfg = cfg or ScoringConfig()
    rows = []
    for ev in results:
        tier, reason, composite, comps, used, expl = score_candidate(
            ev,
            reference,
            cfg,
            (review_summaries or {}).get(ev.candidate_key),
        )
        rows.append((tier, reason, composite, comps, used, expl, ev))
    rows.sort(key=lambda r: (TIER_ORDER[r[0]], -(r[2] if r[2] is not None else -1.0)))
    return [
        ScoredCandidate(
            rank=i,
            candidate_key=ev.candidate_key,
            tier=tier,
            tier_reason=reason,
            composite=composite,
            components=comps,
            components_used=used,
            explanation=expl,
            config_version=cfg.version,
            evaluation=ev,
        )
        for i, (tier, reason, composite, comps, used, expl, ev) in enumerate(rows, start=1)
    ]
