"""Tasks and test cases.

Hidden test inputs and expected values, and the reference implementation, are returned
to admins only.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from aicb.api.deps import CurrentUser, Db, Page, paginate
from aicb.api.errors import ApiError
from aicb.db.importer import active_version
from aicb.db.models import CandidateSolution, DatasetVersion, Task, TestCase
from aicb.serialization import to_display

router = APIRouter(tags=["tasks"])


def resolve_version(db: Session, version: str | None) -> DatasetVersion:
    row = db.scalar(select(DatasetVersion).where(DatasetVersion.version == version)) if version else active_version(db)
    if row is None:
        raise ApiError(404, "not_found", "dataset version not found (import a dataset first)")
    return row


def get_task(db: Session, key: str, version: str | None = None) -> Task:
    v = resolve_version(db, version)
    task = db.scalar(select(Task).where(Task.dataset_version_id == v.id, or_(Task.task_key == key, Task.slug == key)))
    if task is None:
        raise ApiError(404, "not_found", f"task {key!r} not found in dataset {v.version}")
    return task


def task_summary(t: Task) -> dict[str, Any]:
    cases = t.compiled.get("test_cases", [])
    return {
        "id": str(t.id),
        "task_key": t.task_key,
        "slug": t.slug,
        "title": t.title,
        "category": t.category,
        "subcategory": t.subcategory,
        "difficulty": t.difficulty,
        "public_tests": sum(1 for c in cases if c["visibility"] == "public"),
        "hidden_tests": sum(1 for c in cases if c["visibility"] == "hidden"),
        "has_performance": bool(t.compiled.get("performance")),
    }


def case_out(c: TestCase, full: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "case_key": c.case_key,
        "visibility": c.visibility,
        "critical": c.critical,
        "tags": c.tags,
        "description": c.description,
        "expected_source": c.expected_source,
        "timeout_s": c.timeout_s,
    }
    if full or c.visibility == "public":
        out.update(
            input_display=to_display(c.args, 2000),
            expected_display=f"raises {c.expect_error}" if c.expect_error else to_display(c.expected, 2000),
            # Raw values use the tagged JSON encoding (see aicb.serialization).
            args=c.args,
            kwargs=c.kwargs,
            expected=None if c.expect_error else c.expected,
            expect_error=c.expect_error,
        )
    return out


@router.get("/tasks")
def list_tasks(
    db: Db,
    user: CurrentUser,
    page: Page,
    category: str | None = None,
    subcategory: str | None = None,
    difficulty: str | None = None,
    q: str | None = Query(None, max_length=100),
    version: str | None = None,
) -> dict[str, Any]:
    v = resolve_version(db, version)
    query = select(Task).where(Task.dataset_version_id == v.id)
    if category:
        query = query.where(Task.category == category)
    if subcategory:
        query = query.where(Task.subcategory == subcategory)
    if difficulty:
        query = query.where(Task.difficulty == difficulty)
    if q:
        like = f"%{q.lower()}%"
        query = query.where(
            or_(
                func.lower(Task.title).like(like),
                func.lower(Task.task_key).like(like),
                func.lower(Task.slug).like(like),
                func.lower(Task.description).like(like),
            )
        )
    result = paginate(db, query.order_by(Task.task_key), page, task_summary)
    result["dataset_version"] = v.version
    return result


@router.get("/tasks/facets")
def facets(db: Db, user: CurrentUser, version: str | None = None) -> dict[str, Any]:
    v = resolve_version(db, version)
    rows = db.execute(
        select(Task.category, Task.subcategory, Task.difficulty, func.count())
        .where(Task.dataset_version_id == v.id)
        .group_by(Task.category, Task.subcategory, Task.difficulty)
    ).all()
    cats: dict[str, dict[str, int]] = {}
    diffs: dict[str, int] = {}
    for cat, sub, diff, n in rows:
        cats.setdefault(cat, {})
        cats[cat][sub] = cats[cat].get(sub, 0) + n
        diffs[diff] = diffs.get(diff, 0) + n
    return {"dataset_version": v.version, "categories": cats, "difficulties": diffs}


@router.get("/tasks/{key}")
def task_detail(db: Db, user: CurrentUser, key: str, version: str | None = None) -> dict[str, Any]:
    task = get_task(db, key, version)
    c = task.compiled
    is_admin = user.role == "admin"
    perf = c.get("performance")
    out = {
        **task_summary(task),
        "description": task.description,
        "input_spec": c["input_spec"],
        "output_spec": c["output_spec"],
        "constraints": c["constraints"],
        "expected_behavior": c["expected_behavior"],
        "known_failure_patterns": c["known_failure_patterns"],
        "invocation": {"kind": c["invocation"]["kind"], "entry_point": c["invocation"]["entry_point"]},
        "comparison": c["comparison"],
        "limits": c["limits"],
        "performance": (
            {
                "sizes": [w["size"] for w in perf["workloads"]],
                "repeats": perf["repeats"],
                "timeout_s": perf["timeout_s"],
                "note": perf.get("note"),
            }
            if perf
            else None
        ),
        "examples": [case_out(tc, False) for tc in task.test_cases if tc.visibility == "public"],
        "content_sha256": task.content_sha256,
        "dataset_version": task.dataset_version.version,
        "synthetic": c.get("synthetic", True),
        "candidate_count": _candidate_count(db, task),
    }
    if is_admin:
        out["reference_code"] = task.reference_code
    return out


def _candidate_count(db: Session, task: Task) -> int:
    return (
        db.scalar(select(func.count()).select_from(CandidateSolution).where(CandidateSolution.task_id == task.id)) or 0
    )


@router.get("/tasks/{key}/tests")
def task_tests(
    db: Db,
    user: CurrentUser,
    key: str,
    version: str | None = None,
    visibility: str | None = Query(None, pattern="^(public|hidden)$"),
) -> dict[str, Any]:
    task = get_task(db, key, version)
    full = user.role == "admin"
    cases = [tc for tc in task.test_cases if visibility is None or tc.visibility == visibility]
    return {"task_key": task.task_key, "hidden_details_visible": full, "items": [case_out(tc, full) for tc in cases]}
