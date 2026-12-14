"""Reports, analytics, dataset management and settings."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select

from aicb import __version__
from aicb.api.deps import AdminUser, CurrentUser, Db, Page, ViewerOrAdmin, paginate, parse_uuid
from aicb.api.errors import ApiError
from aicb.api.routers.benchmark import get_run
from aicb.config import get_settings
from aicb.dataset.loader import DatasetError, load_task_specs
from aicb.db.importer import ImportConflict, active_version, import_dataset
from aicb.db.models import (
    BenchmarkRun,
    CandidateEvaluation,
    CandidateIdentity,
    CandidateSolution,
    DatasetVersion,
    EvaluationReport,
    HumanReview,
    PairwiseComparison,
    Task,
    User,
)
from aicb.reports.builder import FLAWED, build_report
from aicb.sandbox.executors import get_executor


def _pairs(result: Any) -> dict[Any, Any]:
    return {row[0]: row[1] for row in result}


router = APIRouter()

# ---------------------------------------------------------------------------- reports

MEDIA = {"json": "application/json", "csv": "text/csv; charset=utf-8", "html": "text/html; charset=utf-8"}


def report_out(r: EvaluationReport) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "run_id": str(r.run_id),
        "format": r.format,
        "filename": r.filename,
        "size_bytes": r.size_bytes,
        "content_sha256": r.content_sha256,
        "created_at": r.created_at.isoformat(),
    }


class ReportIn(BaseModel):
    run_id: str
    format: Literal["json", "csv", "html"]


@router.post("/reports", status_code=status.HTTP_201_CREATED, tags=["reports"])
def create_report(db: Db, user: ViewerOrAdmin, body: ReportIn) -> dict[str, Any]:
    run = get_run(db, body.run_id)
    if run.status not in ("completed", "cancelled"):
        raise ApiError(409, "conflict", "reports can be generated for finished runs only")
    return report_out(build_report(db, run, body.format, user.id))


@router.get("/reports", tags=["reports"])
def list_reports(db: Db, _: ViewerOrAdmin, page: Page, run_id: str | None = None) -> dict[str, Any]:
    query = select(EvaluationReport).order_by(EvaluationReport.created_at.desc())
    if run_id:
        query = query.where(EvaluationReport.run_id == parse_uuid(run_id, "run_id"))
    return paginate(db, query, page, report_out)


@router.get("/reports/{report_id}/download", tags=["reports"])
def download_report(db: Db, _: ViewerOrAdmin, report_id: str) -> Response:
    r = db.get(EvaluationReport, parse_uuid(report_id))
    if r is None:
        raise ApiError(404, "not_found", "report not found")
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", r.filename)
    return Response(
        r.content,
        media_type=MEDIA[r.format],
        headers={
            "Content-Disposition": f'attachment; filename="{safe}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )


# -------------------------------------------------------------------------- analytics


@router.get("/analytics/overview", tags=["analytics"])
def overview(db: Db, user: CurrentUser) -> dict[str, Any]:
    v = active_version(db)
    out: dict[str, Any] = {"dataset": None, "runs": {}, "latest_run": None, "reviews": {}}
    if v is not None:
        by_cat = _pairs(
            db.execute(
                select(Task.category, func.count()).where(Task.dataset_version_id == v.id).group_by(Task.category)
            ).all()
        )
        by_diff = _pairs(
            db.execute(
                select(Task.difficulty, func.count()).where(Task.dataset_version_id == v.id).group_by(Task.difficulty)
            ).all()
        )
        kinds = _pairs(
            db.execute(
                select(CandidateIdentity.kind, func.count())
                .join(CandidateSolution, CandidateSolution.id == CandidateIdentity.candidate_id)
                .join(Task, Task.id == CandidateSolution.task_id)
                .where(Task.dataset_version_id == v.id)
                .group_by(CandidateIdentity.kind)
            ).all()
        )
        out["dataset"] = {
            "version": v.version,
            "content_sha256": v.content_sha256,
            "tasks": v.task_count,
            "test_cases": v.test_case_count,
            "candidates": v.candidate_count,
            "by_category": by_cat,
            "by_difficulty": by_diff,
            "candidates_by_kind": kinds,
        }
    out["runs"] = _pairs(db.execute(select(BenchmarkRun.status, func.count()).group_by(BenchmarkRun.status)).all())
    latest = db.scalar(
        select(BenchmarkRun)
        .where(BenchmarkRun.status == "completed")
        .order_by(BenchmarkRun.finished_at.desc())
        .limit(1)
    )
    if latest is not None:
        out["latest_run"] = _run_analytics(db, latest, include_kinds=user.role != "reviewer")
    out["reviews"] = {
        "reviews": db.scalar(select(func.count()).select_from(HumanReview)) or 0,
        "pairwise": db.scalar(select(func.count()).select_from(PairwiseComparison)) or 0,
        "reviewers": db.scalar(select(func.count(func.distinct(HumanReview.reviewer_id)))) or 0,
    }
    return out


def _run_analytics(db: Db, run: BenchmarkRun, include_kinds: bool) -> dict[str, Any]:
    rows = db.execute(
        select(
            CandidateEvaluation.tier,
            CandidateEvaluation.composite,
            CandidateEvaluation.counts,
            Task.category,
            Task.difficulty,
            CandidateIdentity.kind,
        )
        .join(Task, Task.id == CandidateEvaluation.task_id)
        .outerjoin(CandidateIdentity, CandidateIdentity.candidate_id == CandidateEvaluation.candidate_id)
        .where(CandidateEvaluation.run_id == run.id, CandidateEvaluation.is_reference.is_(False))
    ).all()
    tiers: Counter[str] = Counter()
    cat: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"candidates": 0, "all_passed": 0, "tests_passed": 0, "tests_total": 0}
    )
    kind_tiers: dict[str, Counter[str]] = defaultdict(Counter)
    for tier, _composite, counts, category, _difficulty, kind in rows:
        tiers[tier or "unscored"] += 1
        c = cat[category]
        c["candidates"] += 1
        c["all_passed"] += tier == "all_passed"
        c["tests_passed"] += (counts or {}).get("passed", 0)
        c["tests_total"] += (counts or {}).get("total", 0)
        kind_tiers[kind or "unknown"][tier or "unscored"] += 1
    flawed = sum(sum(v.values()) for k, v in kind_tiers.items() if k in FLAWED)
    detected = sum(sum(n for t, n in v.items() if t != "all_passed") for k, v in kind_tiers.items() if k in FLAWED)
    out: dict[str, Any] = {
        "run_id": str(run.id),
        "name": run.name,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "candidates": len(rows),
        "tiers": dict(tiers),
        "by_category": {
            k: {**v, "test_pass_rate": round(v["tests_passed"] / v["tests_total"], 4) if v["tests_total"] else None}
            for k, v in sorted(cat.items())
        },
    }
    if include_kinds:
        out["tiers_by_kind"] = {k: dict(v) for k, v in sorted(kind_tiers.items())}
        out["flawed_detection"] = {
            "flawed": flawed,
            "detected": detected,
            "rate": round(detected / flawed, 4) if flawed else None,
        }
    return out


@router.get("/analytics/runs/{run_id}/performance", tags=["analytics"])
def run_performance(db: Db, _: ViewerOrAdmin, run_id: str, task_key: str) -> dict[str, Any]:
    run = get_run(db, run_id)
    evals = db.scalars(
        select(CandidateEvaluation)
        .join(Task, Task.id == CandidateEvaluation.task_id)
        .where(CandidateEvaluation.run_id == run.id, Task.task_key == task_key)
        .order_by(CandidateEvaluation.is_reference.desc(), CandidateEvaluation.rank)
    ).all()
    series = []
    for e in evals:
        series.append(
            {
                "evaluation_id": str(e.id),
                "candidate_key": e.candidate_key,
                "is_reference": e.is_reference,
                "tier": e.tier,
                "growth": (e.performance_summary or {}).get("growth"),
                "memory_growth": (e.performance_summary or {}).get("memory_growth"),
                "points": [
                    {
                        "size": p.size,
                        "status": p.status,
                        "median_ms": p.median_ms,
                        "min_ms": (p.stats or {}).get("min_ms"),
                        "max_ms": (p.stats or {}).get("max_ms"),
                        "cv": (p.stats or {}).get("cv"),
                        "peak_memory_bytes": p.peak_memory_bytes,
                        "output_verified": p.output_verified,
                    }
                    for p in e.performance_results
                ],
            }
        )
    return {
        "run_id": str(run.id),
        "task_key": task_key,
        "series": series,
        "note": "Timings come from repeated runs in one container; compare candidates within this run only.",
    }


# ---------------------------------------------------------------------------- dataset


def version_out(v: DatasetVersion) -> dict[str, Any]:
    return {
        "id": str(v.id),
        "version": v.version,
        "content_sha256": v.content_sha256,
        "tasks": v.task_count,
        "test_cases": v.test_case_count,
        "candidates": v.candidate_count,
        "is_active": v.is_active,
        "build_info": v.build_info,
        "source": v.source_path,
        "created_at": v.created_at.isoformat(),
    }


@router.get("/dataset/versions", tags=["dataset"])
def versions(db: Db, _: CurrentUser) -> list[dict[str, Any]]:
    return [version_out(v) for v in db.scalars(select(DatasetVersion).order_by(DatasetVersion.created_at.desc()))]


@router.get("/dataset/files", tags=["dataset"])
def compiled_files(_: AdminUser) -> list[dict[str, Any]]:
    folder = get_settings().dataset_dir / "compiled"
    return [{"filename": p.name, "size_bytes": p.stat().st_size} for p in sorted(folder.glob("dataset-v*.json"))]


class ImportIn(BaseModel):
    filename: str
    activate: bool = True


@router.post("/dataset/import", tags=["dataset"])
def import_file(db: Db, _: AdminUser, body: ImportIn) -> dict[str, Any]:
    if not re.fullmatch(r"dataset-v[0-9A-Za-z.\-]+\.json", body.filename):
        raise ApiError(422, "invalid_filename", "filename must look like dataset-v<version>.json")
    path = get_settings().dataset_dir / "compiled" / body.filename
    if not path.is_file():
        raise ApiError(404, "not_found", "compiled dataset file not found")
    try:
        result = import_dataset(db, path, activate=body.activate)
    except ImportConflict as exc:
        db.rollback()
        raise ApiError(409, "conflict", str(exc)) from exc
    db.commit()
    return result


@router.post("/dataset/versions/{version_id}/activate", tags=["dataset"])
def activate(db: Db, _: AdminUser, version_id: str) -> dict[str, Any]:
    v = db.get(DatasetVersion, parse_uuid(version_id))
    if v is None:
        raise ApiError(404, "not_found", "dataset version not found")
    for other in db.scalars(select(DatasetVersion)):
        other.is_active = other.id == v.id
    db.commit()
    return version_out(v)


@router.get("/dataset/validate", tags=["dataset"])
def validate(_: AdminUser) -> dict[str, Any]:
    """Validate the authored YAML task files (schema only; nothing is executed)."""
    try:
        specs = load_task_specs(get_settings().dataset_dir / "tasks")
    except DatasetError as exc:
        return {"valid": False, "errors": str(exc).splitlines()[1:]}
    kinds = Counter(str(c.kind) for s in specs for c in s.candidates)
    return {
        "valid": True,
        "tasks": len(specs),
        "candidates": sum(kinds.values()),
        "candidates_by_kind": dict(kinds),
        "by_category": dict(Counter(str(s.category) for s in specs)),
    }


# --------------------------------------------------------------------------- settings


@router.get("/settings", tags=["settings"])
def settings_view(db: Db, _: AdminUser) -> dict[str, Any]:
    s = get_settings()
    executor = get_executor(s.execution_mode)
    available, detail = executor.availability()
    return {
        "version": __version__,
        "env": s.env,
        "database_backend": db.get_bind().dialect.name,
        "execution": {
            "mode": s.execution_mode,
            "available": available,
            "detail": detail,
            "image": s.sandbox_image,
            "runtime": s.sandbox_runtime,
            "memory_mb": s.sandbox_memory_mb,
            "test_memory_mb": s.sandbox_test_memory_mb,
            "cpus": s.sandbox_cpus,
            "pids_limit": s.sandbox_pids_limit,
            "tmpfs_mb": s.sandbox_tmpfs_mb,
            "max_wall_s": s.sandbox_max_wall_s,
        },
        "static_analysis_tools": s.static_analysis_tools,
        "auth": {"jwt_secret_configured": s.jwt_secret is not None, "token_minutes": s.jwt_expiry_minutes},
        "embedded_worker": s.embedded_worker,
        "cors_origins": s.cors_origins,
        "users": db.scalar(select(func.count()).select_from(User)),
    }
