"""Candidate solutions.

Reviewers are refused here: they only see candidates through the blinded review
workspace, so they never learn a candidate's key or identity.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from aicb.api.deps import AdminUser, Db, Page, ViewerOrAdmin, paginate, parse_uuid
from aicb.api.errors import ApiError
from aicb.api.routers.tasks import get_task, resolve_version
from aicb.config import get_settings
from aicb.dataset.schema import CandidateKind
from aicb.db.importer import compiled_task_from_row
from aicb.db.models import CandidateIdentity, CandidateSolution, Task
from aicb.engine.evaluator import structure_check

router = APIRouter(tags=["solutions"])
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def solution_out(
    c: CandidateSolution,
    task_key: str | None = None,
    with_code: bool = False,
    identity: CandidateIdentity | None = None,
) -> dict[str, Any]:
    ident = identity or c.identity
    out: dict[str, Any] = {
        "id": str(c.id),
        "task_id": str(c.task_id),
        "task_key": task_key,
        "candidate_key": c.candidate_key,
        "origin": c.origin,
        "code_sha256": c.code_sha256,
        "lines": c.code.count("\n") + 1,
        "created_at": c.created_at.isoformat(),
        "identity": (
            {
                "kind": ident.kind,
                "title": ident.title,
                "rationale": ident.rationale,
                "expected_outcome": ident.expected_outcome,
                "synthetic": ident.synthetic,
                "source": ident.source,
            }
            if ident
            else None
        ),
    }
    if with_code:
        out["code"] = c.code
    return out


@router.get("/solutions")
def list_solutions(
    db: Db,
    _: ViewerOrAdmin,
    page: Page,
    task_key: str | None = None,
    kind: str | None = None,
    origin: str | None = Query(None, pattern="^(dataset|submitted)$"),
    version: str | None = None,
) -> dict[str, Any]:
    v = resolve_version(db, version)
    query = (
        select(CandidateSolution)
        .join(Task, Task.id == CandidateSolution.task_id)
        .where(Task.dataset_version_id == v.id)
        .options(selectinload(CandidateSolution.identity), selectinload(CandidateSolution.task))
    )
    if task_key:
        query = query.where(Task.task_key == task_key)
    if origin:
        query = query.where(CandidateSolution.origin == origin)
    if kind:
        query = query.join(CandidateIdentity, CandidateIdentity.candidate_id == CandidateSolution.id).where(
            CandidateIdentity.kind == kind
        )
    query = query.order_by(Task.task_key, CandidateSolution.candidate_key)
    return paginate(db, query, page, lambda c: solution_out(c, c.task.task_key))


@router.get("/solutions/{solution_id}")
def get_solution(db: Db, _: ViewerOrAdmin, solution_id: str) -> dict[str, Any]:
    c = db.scalar(
        select(CandidateSolution)
        .where(CandidateSolution.id == parse_uuid(solution_id))
        .options(selectinload(CandidateSolution.identity), selectinload(CandidateSolution.task))
    )
    if c is None:
        raise ApiError(404, "not_found", "solution not found")
    return solution_out(c, c.task.task_key, with_code=True)


class SolutionIn(BaseModel):
    task_key: str
    candidate_key: str = Field(min_length=1, max_length=63)
    code: str = Field(min_length=1)
    kind: CandidateKind | None = None
    title: str | None = Field(default=None, max_length=200)
    rationale: str | None = Field(default=None, max_length=4000)
    synthetic: bool = False
    source: str | None = Field(default=None, max_length=200, description="e.g. the model or person that wrote it")


@router.post("/solutions", status_code=status.HTTP_201_CREATED)
def submit_solution(db: Db, user: AdminUser, body: SolutionIn) -> dict[str, Any]:
    """Store a new candidate. Nothing is executed here; queue a benchmark run to evaluate it."""
    if not KEY_RE.match(body.candidate_key):
        raise ApiError(422, "invalid_key", "candidate_key must be lowercase letters, digits and dashes")
    if len(body.code.encode()) > get_settings().max_candidate_code_bytes:
        raise ApiError(413, "too_large", "candidate code exceeds the configured size limit")
    task = get_task(db, body.task_key)
    if db.scalar(
        select(CandidateSolution).where(
            CandidateSolution.task_id == task.id, CandidateSolution.candidate_key == body.candidate_key
        )
    ):
        raise ApiError(409, "conflict", "a candidate with this key already exists for the task")
    structure = structure_check(compiled_task_from_row(task), body.code)
    sol = CandidateSolution(
        task_id=task.id,
        candidate_key=body.candidate_key,
        code=body.code,
        code_sha256=hashlib.sha256(body.code.encode()).hexdigest(),
        origin="submitted",
        submitted_by_id=user.id,
    )
    db.add(sol)
    db.flush()
    ident = CandidateIdentity(
        candidate_id=sol.id,
        kind=str(body.kind or "unknown"),
        title=body.title or body.candidate_key,
        rationale=body.rationale or "submitted via API",
        synthetic=body.synthetic,
        source=body.source,
    )
    db.add(ident)
    db.commit()
    out = solution_out(sol, task.task_key, with_code=True, identity=ident)
    out["structure"] = structure
    return out
