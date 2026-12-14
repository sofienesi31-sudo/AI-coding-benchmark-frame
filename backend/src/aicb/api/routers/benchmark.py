"""Benchmark runs. The API only queues work; a worker process executes it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from aicb.api.deps import AdminUser, CurrentUser, Db, Page, paginate, parse_uuid
from aicb.api.errors import ApiError
from aicb.api.routers.tasks import resolve_version
from aicb.config import get_settings
from aicb.db.models import BenchmarkRun, DatasetVersion, Task
from aicb.runs import rescore_run

router = APIRouter(tags=["benchmark"])


def run_out(r: BenchmarkRun, version: str | None = None) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "name": r.name,
        "status": r.status,
        "executor": r.executor,
        "config": r.config,
        "progress": r.progress,
        "environment": r.environment,
        "error": r.error,
        "dataset_version_id": str(r.dataset_version_id),
        "dataset_version": version,
        "created_at": r.created_at.isoformat(),
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
    }


class RunIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    task_keys: list[str] | None = Field(default=None, max_length=500)
    candidate_keys: list[str] | None = Field(default=None, max_length=500)
    run_perf: bool = True
    run_static: bool = True
    perf_sizes: list[int] | None = None
    include_human_review: bool = True
    executor: str | None = Field(default=None, description="defaults to the server's execution mode")
    dataset_version: str | None = None


@router.post("/benchmark/run", status_code=status.HTTP_202_ACCEPTED)
def queue_run(db: Db, user: AdminUser, body: RunIn) -> dict[str, Any]:
    settings = get_settings()
    executor = body.executor or settings.execution_mode
    allowed = {settings.execution_mode, "safe"}
    if executor not in allowed:
        raise ApiError(422, "executor_not_allowed", f"executor must be one of {sorted(allowed)}")
    v = resolve_version(db, body.dataset_version)
    if body.task_keys:
        found = set(
            db.scalars(select(Task.task_key).where(Task.dataset_version_id == v.id, Task.task_key.in_(body.task_keys)))
        )
        missing = sorted(set(body.task_keys) - found)
        if missing:
            raise ApiError(422, "unknown_tasks", "unknown task keys", {"missing": missing})
    if body.perf_sizes and any(s <= 0 for s in body.perf_sizes):
        raise ApiError(422, "invalid_sizes", "perf_sizes must be positive")
    run = BenchmarkRun(
        dataset_version_id=v.id,
        name=body.name,
        status="queued",
        executor=executor,
        requested_by_id=user.id,
        config={
            "task_keys": body.task_keys,
            "candidate_keys": body.candidate_keys,
            "run_perf": body.run_perf,
            "run_static": body.run_static,
            "perf_sizes": body.perf_sizes,
            "include_human_review": body.include_human_review,
        },
        progress={"tasks_total": None, "tasks_done": 0},
    )
    db.add(run)
    db.commit()
    return run_out(run, v.version)


@router.get("/benchmark/runs")
def list_runs(db: Db, user: CurrentUser, page: Page, status_filter: str | None = None) -> dict[str, Any]:
    query = select(BenchmarkRun).order_by(BenchmarkRun.created_at.desc())
    if status_filter:
        query = query.where(BenchmarkRun.status == status_filter)
    versions = {v.id: v.version for v in db.scalars(select(DatasetVersion))}
    return paginate(db, query, page, lambda r: run_out(r, versions.get(r.dataset_version_id)))


def get_run(db: Db, run_id: str) -> BenchmarkRun:
    run = db.get(BenchmarkRun, parse_uuid(run_id, "run_id"))
    if run is None:
        raise ApiError(404, "not_found", "run not found")
    return run


@router.get("/benchmark/runs/{run_id}")
def run_detail(db: Db, user: CurrentUser, run_id: str) -> dict[str, Any]:
    run = get_run(db, run_id)
    version = db.get(DatasetVersion, run.dataset_version_id)
    return run_out(run, version.version if version else None)


@router.post("/benchmark/runs/{run_id}/cancel")
def cancel_run(db: Db, _: AdminUser, run_id: str) -> dict[str, Any]:
    run = get_run(db, run_id)
    if run.status not in ("queued", "running"):
        raise ApiError(409, "conflict", f"run is already {run.status}")
    run.status = "cancelled"
    db.commit()
    return run_out(run)


@router.post("/benchmark/runs/{run_id}/rescore")
def rescore(db: Db, _: AdminUser, run_id: str) -> dict[str, Any]:
    """Recompute scores from stored evidence and the current human reviews. Executes no code."""
    run = get_run(db, run_id)
    if run.status != "completed":
        raise ApiError(409, "conflict", "only completed runs can be re-scored")
    return {"run_id": str(run.id), "rescored": rescore_run(db, run)}
