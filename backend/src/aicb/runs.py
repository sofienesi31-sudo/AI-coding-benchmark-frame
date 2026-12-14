"""Execute and persist benchmark runs (used by the worker and the CLI).

A run evaluates, for each selected task, the reference (baseline) and every selected
candidate in the sandbox, scores them, and stores every piece of evidence in its own
table. Nothing is executed in the API process.
"""

from __future__ import annotations

import logging
import platform
import socket
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from aicb import __version__
from aicb.db.importer import compiled_task_from_row
from aicb.db.models import (
    BenchmarkRun,
    CandidateEvaluation,
    CandidateSolution,
    HumanReview,
    PerformanceResult,
    StaticAnalysisResult,
    Task,
    TestResult,
)
from aicb.engine import evaluator as engine
from aicb.review.aggregate import summarize_reviews
from aicb.sandbox.executors import Executor, get_executor
from aicb.scoring.scorer import ScoredCandidate, ScoringConfig, score_task

log = logging.getLogger(__name__)


def claim_next_run(session: Session, worker_id: str) -> BenchmarkRun | None:
    """Atomically move the oldest queued run to 'running'. Safe with several workers."""
    candidates = session.scalars(
        select(BenchmarkRun.id).where(BenchmarkRun.status == "queued").order_by(BenchmarkRun.created_at).limit(5)
    ).all()
    for run_id in candidates:
        result = session.execute(
            update(BenchmarkRun)
            .where(BenchmarkRun.id == run_id, BenchmarkRun.status == "queued")
            .values(status="running", started_at=datetime.now(UTC), worker_id=worker_id)
        )
        session.commit()
        if result.rowcount == 1:  # type: ignore[attr-defined]
            return session.get(BenchmarkRun, run_id)
    return None


def _selected_tasks(session: Session, run: BenchmarkRun) -> list[Task]:
    query = select(Task).where(Task.dataset_version_id == run.dataset_version_id).order_by(Task.task_key)
    keys = run.config.get("task_keys")
    if keys:
        query = query.where(Task.task_key.in_(keys))
    return list(session.scalars(query.options(selectinload(Task.test_cases), selectinload(Task.candidates))))


def review_summaries(session: Session, candidate_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    reviews = session.scalars(
        select(HumanReview).where(HumanReview.candidate_id.in_(candidate_ids)).options(selectinload(HumanReview.scores))
    ).all()
    grouped: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for r in reviews:
        grouped.setdefault(r.candidate_id, []).append(
            {"reviewer_id": str(r.reviewer_id), "scores": {s.criterion: s.score for s in r.scores}}
        )
    return {cid: summarize_reviews(items) for cid, items in grouped.items()}


def execute_run(
    session: Session,
    run: BenchmarkRun,
    executor: Executor | None = None,
    progress: Callable[[str], None] | None = None,
) -> BenchmarkRun:
    cfg = run.config or {}
    executor = executor or get_executor(run.executor)
    scoring = ScoringConfig(**cfg.get("scoring", {}))
    tasks = _selected_tasks(session, run)
    keys = set(cfg.get("candidate_keys") or [])
    run.environment = {
        "aicb_version": __version__,
        "host_python": platform.python_version(),
        "platform": platform.platform(),
        "worker_host": socket.gethostname(),
        "executor": executor.name,
    }
    run.progress = {"tasks_total": len(tasks), "tasks_done": 0, "current": None}
    session.commit()
    try:
        for index, task_row in enumerate(tasks, start=1):
            session.refresh(run)
            if run.status == "cancelled":
                break
            run.progress = {**run.progress, "current": task_row.task_key}
            session.commit()
            candidates = [c for c in task_row.candidates if not keys or c.candidate_key in keys]
            evaluate_and_store(session, run, task_row, candidates, executor, scoring, cfg, progress)
            run.progress = {**run.progress, "tasks_done": index, "current": None}
            session.commit()
        if run.status != "cancelled":
            run.status = "completed"
    except Exception as exc:  # recorded on the run; the worker keeps going
        log.exception("run %s failed", run.id)
        session.rollback()
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"[:2000]
    run.finished_at = datetime.now(UTC)
    session.commit()
    return run


def evaluate_and_store(
    session: Session,
    run: BenchmarkRun,
    task_row: Task,
    candidates: list[CandidateSolution],
    executor: Executor,
    scoring: ScoringConfig,
    cfg: dict[str, Any],
    progress: Callable[[str], None] | None = None,
) -> list[ScoredCandidate]:
    task = compiled_task_from_row(task_row)
    reference, results = engine.evaluate_task(
        task,
        [(c.candidate_key, c.code) for c in candidates],
        executor,
        run_static=cfg.get("run_static", True),
        run_perf=cfg.get("run_perf", True),
        perf_sizes=cfg.get("perf_sizes"),
        progress=progress,
    )
    by_key = {c.candidate_key: c for c in candidates}
    summaries = review_summaries(session, [c.id for c in candidates]) if cfg.get("include_human_review", True) else {}
    scored = score_task(
        task, reference, results, scoring, {k: summaries[c.id] for k, c in by_key.items() if c.id in summaries}
    )
    cases = {tc.case_key: tc.id for tc in task_row.test_cases}
    if reference is not None:
        _store(session, run, task_row, None, reference, None, cases, scoring)
    for row in scored:
        _store(session, run, task_row, by_key[row.candidate_key], row.evaluation, row, cases, scoring)
    session.commit()
    return scored


def _store(
    session: Session,
    run: BenchmarkRun,
    task_row: Task,
    cand: CandidateSolution | None,
    ev: engine.CandidateEvaluation,
    scored: ScoredCandidate | None,
    cases: dict[str, uuid.UUID],
    scoring: ScoringConfig,
) -> CandidateEvaluation:
    perf = ev.performance
    row = CandidateEvaluation(
        run_id=run.id,
        task_id=task_row.id,
        candidate_id=cand.id if cand else None,
        is_reference=cand is None,
        candidate_key=ev.candidate_key,
        code_sha256=ev.code_sha256,
        status=ev.status,
        detail=ev.detail,
        structure=ev.structure,
        counts=ev.counts,
        coverage=ev.coverage,
        execution=ev.execution,
        limitations=ev.limitations,
        performance_summary=(
            {"growth": perf.growth, "memory_growth": perf.memory_growth, "note": perf.note} if perf else None
        ),
        static_metrics=ev.static.metrics,
        static_tools=ev.static.tools,
        engine_record=ev.model_dump(mode="json"),
    )
    if scored is not None:
        _apply_score(row, scored, scoring)
    session.add(row)
    session.flush()
    for pos, t in enumerate(ev.tests):
        session.add(
            TestResult(
                evaluation_id=row.id,
                test_case_id=cases.get(t.test_id),
                position=pos,
                case_key=t.test_id,
                visibility=t.visibility,
                critical=t.critical,
                tags=t.tags,
                status=t.status,
                input_display=t.input_display,
                expected_display=t.expected_display,
                actual_display=t.actual_display,
                reason=t.reason,
                error_type=t.error_type,
                error_message=t.error_message,
                error_line=t.error_line,
                traceback=t.traceback,
                stdout=t.stdout,
                duration_ms=t.duration_ms,
                peak_memory_bytes=t.peak_memory_bytes,
            )
        )
    for p in perf.points if perf else []:
        session.add(
            PerformanceResult(
                evaluation_id=row.id,
                workload_key=p.workload_id,
                size=p.size,
                status=p.status,
                stats=p.stats,
                timings_ms=p.timings_ms,
                median_ms=p.stats.get("median_ms"),
                peak_memory_bytes=p.peak_memory_bytes,
                output_verified=p.output_verified,
                verification_note=p.verification_note,
                error=p.error,
            )
        )
    for f in ev.static.findings:
        session.add(
            StaticAnalysisResult(
                evaluation_id=row.id,
                tool=f.tool,
                rule=f.rule,
                severity=f.severity,
                message=f.message,
                line=f.line,
                column=f.column,
            )
        )
    return row


def _apply_score(row: CandidateEvaluation, scored: ScoredCandidate, scoring: ScoringConfig) -> None:
    row.tier = scored.tier
    row.tier_reason = scored.tier_reason
    row.composite = scored.composite
    row.rank = scored.rank
    row.components = {k: v.model_dump(mode="json") for k, v in scored.components.items()}
    row.explanation = scored.explanation
    row.scoring_config = {**scoring.model_dump(mode="json"), "scored_at": datetime.now(UTC).isoformat()}


def rescore_run(session: Session, run: BenchmarkRun, scoring: ScoringConfig | None = None) -> int:
    """Recompute scores from stored evidence plus current human reviews. Executes nothing."""
    scoring = scoring or ScoringConfig(**(run.config or {}).get("scoring", {}))
    rows = session.scalars(select(CandidateEvaluation).where(CandidateEvaluation.run_id == run.id)).all()
    by_task: dict[uuid.UUID, list[CandidateEvaluation]] = {}
    for r in rows:
        by_task.setdefault(r.task_id, []).append(r)
    count = 0
    for task_id, group in by_task.items():
        task = compiled_task_from_row(session.get(Task, task_id))  # type: ignore[arg-type]
        ref_row = next((r for r in group if r.is_reference), None)
        cand_rows = [r for r in group if not r.is_reference]
        reference = engine.CandidateEvaluation.model_validate(ref_row.engine_record) if ref_row else None
        results = [engine.CandidateEvaluation.model_validate(r.engine_record) for r in cand_rows]
        summaries = review_summaries(session, [r.candidate_id for r in cand_rows if r.candidate_id])
        key_to_id = {r.candidate_key: r.candidate_id for r in cand_rows}
        scored = score_task(
            task, reference, results, scoring, {k: summaries[cid] for k, cid in key_to_id.items() if cid in summaries}
        )
        by_key = {r.candidate_key: r for r in cand_rows}
        for s in scored:
            _apply_score(by_key[s.candidate_key], s, scoring)
            count += 1
    session.commit()
    return count
