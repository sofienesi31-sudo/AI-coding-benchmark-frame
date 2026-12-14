"""Import a compiled dataset version into the database (idempotent)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from aicb.dataset.loader import load_compiled
from aicb.dataset.schema import CompiledDataset, CompiledTask
from aicb.db.models import CandidateIdentity, CandidateSolution, DatasetVersion, Task, TestCase

SCHEMA_VERSION = "1"


class ImportConflict(ValueError):
    pass


def task_record(task: CompiledTask) -> dict[str, Any]:
    """The compiled task as stored in ``tasks.compiled``: candidates live in their own tables."""
    return task.model_dump(mode="json", exclude={"candidates"})


def compiled_task_from_row(row: Task) -> CompiledTask:
    return CompiledTask.model_validate({**row.compiled, "candidates": []})


def import_dataset(session: Session, path: Path, *, activate: bool = True) -> dict[str, Any]:
    dataset: CompiledDataset = load_compiled(path)
    existing = session.scalar(select(DatasetVersion).where(DatasetVersion.version == dataset.version))
    if existing is not None:
        if existing.content_sha256 != dataset.content_sha256:
            raise ImportConflict(
                f"dataset version {dataset.version} already exists with different content "
                f"({existing.content_sha256[:12]} vs {dataset.content_sha256[:12]}); bump the version"
            )
        if activate and not existing.is_active:
            _activate(session, existing)
        return {"version": dataset.version, "status": "already_imported", "id": str(existing.id)}

    version = DatasetVersion(
        version=dataset.version,
        content_sha256=dataset.content_sha256,
        schema_version=SCHEMA_VERSION,
        task_count=len(dataset.tasks),
        test_case_count=sum(len(t.test_cases) for t in dataset.tasks),
        candidate_count=sum(len(t.candidates) for t in dataset.tasks),
        build_info={**dataset.build_info, "built_at": dataset.built_at, "name": dataset.name},
        source_path=path.name,
        is_active=False,
    )
    session.add(version)
    session.flush()
    for ct in dataset.tasks:
        row = Task(
            dataset_version_id=version.id,
            task_key=ct.id,
            slug=ct.slug,
            title=ct.title,
            category=str(ct.category),
            subcategory=ct.subcategory,
            difficulty=str(ct.difficulty),
            description=ct.description,
            reference_code=ct.reference,
            content_sha256=ct.content_sha256,
            compiled=task_record(ct),
        )
        session.add(row)
        session.flush()
        for pos, case in enumerate(ct.test_cases):
            session.add(
                TestCase(
                    task_id=row.id,
                    case_key=case.id,
                    position=pos,
                    visibility=case.visibility,
                    critical=case.critical,
                    tags=case.tags,
                    description=case.description,
                    args=case.args,
                    kwargs=case.kwargs,
                    expected=case.expected,
                    expect_error=case.expect_error,
                    expected_source=case.expected_source,
                    timeout_s=case.timeout_s,
                )
            )
        for cand in ct.candidates:
            sol = CandidateSolution(
                task_id=row.id,
                candidate_key=cand.key,
                code=cand.code,
                code_sha256=hashlib.sha256(cand.code.encode()).hexdigest(),
                origin="dataset",
            )
            session.add(sol)
            session.flush()
            session.add(
                CandidateIdentity(
                    candidate_id=sol.id,
                    kind=str(cand.kind),
                    title=cand.title,
                    rationale=cand.rationale,
                    expected_outcome=cand.expected_outcome,
                    synthetic=cand.origin == "synthetic",
                    source=f"dataset {dataset.version}",
                )
            )
    if activate:
        _activate(session, version)
    session.flush()
    return {
        "version": dataset.version,
        "status": "imported",
        "id": str(version.id),
        "tasks": version.task_count,
        "test_cases": version.test_case_count,
        "candidates": version.candidate_count,
    }


def _activate(session: Session, version: DatasetVersion) -> None:
    session.execute(update(DatasetVersion).values(is_active=False))
    version.is_active = True


def active_version(session: Session) -> DatasetVersion | None:
    return session.scalar(select(DatasetVersion).where(DatasetVersion.is_active.is_(True)))
