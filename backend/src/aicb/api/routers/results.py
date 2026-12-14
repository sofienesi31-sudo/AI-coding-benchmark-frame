"""Evaluation results and side-by-side comparison.

Reviewers are refused (candidate keys and results would break blinding). For viewers,
inputs, expected values and outputs of hidden tests are redacted; status and error type
remain visible.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from aicb.api.deps import Db, Page, ViewerOrAdmin, paginate, parse_uuid
from aicb.api.errors import ApiError
from aicb.db.models import CandidateEvaluation, CandidateIdentity, CandidateSolution, Task, TestResult, User

router = APIRouter(tags=["results"])
REDACTED = "(hidden test: details restricted to admins)"


def _identity_map(db: Session, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, CandidateIdentity]:
    real = [i for i in ids if i is not None]
    if not real:
        return {}
    return {
        i.candidate_id: i for i in db.scalars(select(CandidateIdentity).where(CandidateIdentity.candidate_id.in_(real)))
    }


def evaluation_summary(e: CandidateEvaluation, task: Task | None, ident: CandidateIdentity | None) -> dict[str, Any]:
    perf = e.performance_summary or {}
    return {
        "id": str(e.id),
        "run_id": str(e.run_id),
        "task_key": task.task_key if task else None,
        "task_title": task.title if task else None,
        "category": task.category if task else None,
        "difficulty": task.difficulty if task else None,
        "candidate_id": str(e.candidate_id) if e.candidate_id else None,
        "candidate_key": e.candidate_key,
        "is_reference": e.is_reference,
        "kind": ident.kind if ident else ("reference" if e.is_reference else None),
        "status": e.status,
        "detail": e.detail,
        "tier": e.tier,
        "tier_reason": e.tier_reason,
        "composite": e.composite,
        "rank": e.rank,
        "components": {k: (v or {}).get("score") for k, v in (e.components or {}).items()},
        "counts": e.counts,
        "coverage_ratio": (e.coverage or {}).get("ratio"),
        "growth": perf.get("growth"),
        "memory_growth": perf.get("memory_growth"),
    }


def test_out(t: TestResult, user: User) -> dict[str, Any]:
    hide = t.visibility == "hidden" and user.role != "admin"
    return {
        "case_key": t.case_key,
        "visibility": t.visibility,
        "critical": t.critical,
        "tags": t.tags,
        "status": t.status,
        "duration_ms": t.duration_ms,
        "peak_memory_bytes": t.peak_memory_bytes,
        "error_type": t.error_type,
        "error_line": t.error_line,
        "input_display": REDACTED if hide else t.input_display,
        "expected_display": None if hide else t.expected_display,
        "actual_display": None if hide else t.actual_display,
        "reason": (REDACTED if t.status != "passed" else None) if hide else t.reason,
        "error_message": None if hide else t.error_message,
        "traceback": None if hide else t.traceback,
        "stdout": None if hide else t.stdout,
    }


def _load(db: Session, evaluation_id: str) -> CandidateEvaluation:
    e = db.scalar(
        select(CandidateEvaluation)
        .where(CandidateEvaluation.id == parse_uuid(evaluation_id))
        .options(
            selectinload(CandidateEvaluation.test_results),
            selectinload(CandidateEvaluation.performance_results),
            selectinload(CandidateEvaluation.static_results),
            selectinload(CandidateEvaluation.task),
        )
    )
    if e is None:
        raise ApiError(404, "not_found", "evaluation not found")
    return e


def evaluation_detail(db: Session, e: CandidateEvaluation, user: User) -> dict[str, Any]:
    ident = _identity_map(db, [e.candidate_id]).get(e.candidate_id) if e.candidate_id else None
    code = None
    if e.candidate_id:
        cand = db.get(CandidateSolution, e.candidate_id)
        code = cand.code if cand else None
    elif e.is_reference and user.role == "admin":
        code = e.task.reference_code
    return {
        **evaluation_summary(e, e.task, ident),
        "identity": (
            {
                "kind": ident.kind,
                "title": ident.title,
                "rationale": ident.rationale,
                "expected_outcome": ident.expected_outcome,
                "synthetic": ident.synthetic,
            }
            if ident
            else None
        ),
        "code": code,
        "code_sha256": e.code_sha256,
        "structure": e.structure,
        "coverage": e.coverage,
        "execution": e.execution,
        "limitations": e.limitations,
        "explanation": e.explanation,
        "components_detail": e.components,
        "scoring_config": e.scoring_config,
        "tests": [test_out(t, user) for t in e.test_results],
        "performance": {
            "summary": e.performance_summary,
            "points": [
                {
                    "workload_key": p.workload_key,
                    "size": p.size,
                    "status": p.status,
                    "median_ms": p.median_ms,
                    "stats": p.stats,
                    "timings_ms": p.timings_ms,
                    "peak_memory_bytes": p.peak_memory_bytes,
                    "output_verified": p.output_verified,
                    "verification_note": p.verification_note,
                    "error": p.error,
                }
                for p in e.performance_results
            ],
        },
        "static": {
            "findings": [
                {
                    "tool": f.tool,
                    "rule": f.rule,
                    "severity": f.severity,
                    "message": f.message,
                    "file": f.file,
                    "line": f.line,
                    "column": f.column,
                }
                for f in e.static_results
            ],
            "metrics": e.static_metrics,
            "tools": e.static_tools,
        },
    }


@router.get("/results")
def list_results(
    db: Db,
    user: ViewerOrAdmin,
    page: Page,
    run_id: str = Query(...),
    task_key: str | None = None,
    tier: str | None = None,
    category: str | None = None,
    kind: str | None = None,
    include_reference: bool = False,
) -> dict[str, Any]:
    query = (
        select(CandidateEvaluation)
        .join(Task, Task.id == CandidateEvaluation.task_id)
        .where(CandidateEvaluation.run_id == parse_uuid(run_id, "run_id"))
        .options(selectinload(CandidateEvaluation.task))
    )
    if task_key:
        query = query.where(Task.task_key == task_key)
    if tier:
        query = query.where(CandidateEvaluation.tier == tier)
    if category:
        query = query.where(Task.category == category)
    if kind:
        query = query.where(
            CandidateEvaluation.candidate_id.in_(
                select(CandidateIdentity.candidate_id).where(CandidateIdentity.kind == kind)
            )
        )
    if not include_reference:
        query = query.where(CandidateEvaluation.is_reference.is_(False))
    query = query.order_by(Task.task_key, CandidateEvaluation.is_reference.desc(), CandidateEvaluation.rank)
    result = paginate(db, query, page, lambda e: e)
    idents = _identity_map(db, [e.candidate_id for e in result["items"]])
    result["items"] = [
        evaluation_summary(e, e.task, idents.get(e.candidate_id) if e.candidate_id else None) for e in result["items"]
    ]
    return result


@router.get("/results/compare")
def compare(
    db: Db, user: ViewerOrAdmin, ids: str = Query(..., description="two or more evaluation ids, comma separated")
) -> dict[str, Any]:
    id_list = [i.strip() for i in ids.split(",") if i.strip()]
    if not 2 <= len(id_list) <= 4:
        raise ApiError(422, "invalid_ids", "compare between 2 and 4 evaluations")
    evaluations = [_load(db, i) for i in id_list]
    if len({e.task_id for e in evaluations}) != 1:
        raise ApiError(422, "different_tasks", "evaluations must belong to the same task")
    details = [evaluation_detail(db, e, user) for e in evaluations]
    case_keys: list[str] = []
    for d in details:
        for t in d["tests"]:
            if t["case_key"] not in case_keys:
                case_keys.append(t["case_key"])
    tests_aligned = []
    for key in case_keys:
        row: dict[str, Any] = {"case_key": key, "results": []}
        for d in details:
            t = next((x for x in d["tests"] if x["case_key"] == key), None)
            row["results"].append(t)
            if t:
                row.setdefault("visibility", t["visibility"])
                row.setdefault("critical", t["critical"])
                row.setdefault("input_display", t["input_display"])
                row.setdefault("expected_display", t["expected_display"])
        statuses = {r["status"] for r in row["results"] if r}
        row["differs"] = len(statuses) > 1
        tests_aligned.append(row)
    sizes = sorted({p["size"] for d in details for p in d["performance"]["points"]})
    perf_aligned = [
        {"size": s, "results": [next((p for p in d["performance"]["points"] if p["size"] == s), None) for d in details]}
        for s in sizes
    ]
    return {
        "task_key": details[0]["task_key"],
        "evaluations": details,
        "tests": tests_aligned,
        "performance": perf_aligned,
        "differing_tests": sum(1 for r in tests_aligned if r["differs"]),
    }


@router.get("/results/{evaluation_id}")
def result_detail(db: Db, user: ViewerOrAdmin, evaluation_id: str) -> dict[str, Any]:
    return evaluation_detail(db, _load(db, evaluation_id), user)
