"""Relational schema (SQLAlchemy 2.0, portable between PostgreSQL and SQLite).

Notes
-----
* Primary keys are UUIDs. Every table has ``created_at``; mutable tables ``updated_at``.
* ``candidate_identities`` is split from ``candidate_solutions`` so the review workspace
  can load code without ever joining the identity (kind, rationale) of a candidate.
* ``tasks.compiled`` keeps the exact compiled-task record of the dataset version, so a
  run can always be reproduced from the database alone. Normalised columns exist for
  filtering and indexing.
* Automated evidence (test, performance, static results) and human evidence (reviews,
  pairwise comparisons) live in separate tables and are never merged.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


ROLES = ("admin", "reviewer", "viewer")
RUN_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
TIERS = ("all_passed", "partial", "critical_failure", "not_evaluable")
PAIRWISE = ("a_better", "b_better", "equivalent", "both_poor", "insufficient_evidence")
REPORT_FORMATS = ("json", "csv", "html")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(_in("role", ROLES), name="ck_users_role"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class DatasetVersion(TimestampMixin, Base):
    __tablename__ = "dataset_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    version: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(20), nullable=False)
    task_count: Mapped[int] = mapped_column(Integer, nullable=False)
    test_case_count: Mapped[int] = mapped_column(Integer, nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False)
    build_info: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source_path: Mapped[str | None] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text)

    tasks: Mapped[list[Task]] = relationship(back_populates="dataset_version", cascade="all, delete-orphan")


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("dataset_version_id", "task_key", name="uq_tasks_version_key"),
        UniqueConstraint("dataset_version_id", "slug", name="uq_tasks_version_slug"),
        CheckConstraint(_in("difficulty", ("easy", "medium", "hard")), name="ck_tasks_difficulty"),
        Index("ix_tasks_category", "category", "subcategory"),
        Index("ix_tasks_difficulty", "difficulty"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_key: Mapped[str] = mapped_column(String(20), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    subcategory: Mapped[str] = mapped_column(String(40), nullable=False)
    difficulty: Mapped[str] = mapped_column(String(10), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    reference_code: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    compiled: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    dataset_version: Mapped[DatasetVersion] = relationship(back_populates="tasks")
    test_cases: Mapped[list[TestCase]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="TestCase.position"
    )
    candidates: Mapped[list[CandidateSolution]] = relationship(back_populates="task", cascade="all, delete-orphan")


class TestCase(TimestampMixin, Base):
    __tablename__ = "test_cases"
    __table_args__ = (
        UniqueConstraint("task_id", "case_key", name="uq_test_cases_task_key"),
        CheckConstraint(_in("visibility", ("public", "hidden")), name="ck_test_cases_visibility"),
        CheckConstraint(_in("expected_source", ("authored", "reference")), name="ck_test_cases_source"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    case_key: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    visibility: Mapped[str] = mapped_column(String(10), nullable=False)
    critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    description: Mapped[str | None] = mapped_column(Text)
    args: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    kwargs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    expected: Mapped[Any] = mapped_column(JSON, nullable=True)
    expect_error: Mapped[str | None] = mapped_column(String(80))
    expected_source: Mapped[str] = mapped_column(String(12), nullable=False)
    timeout_s: Mapped[float] = mapped_column(Float, nullable=False)

    task: Mapped[Task] = relationship(back_populates="test_cases")


class CandidateSolution(TimestampMixin, Base):
    __tablename__ = "candidate_solutions"
    __table_args__ = (
        UniqueConstraint("task_id", "candidate_key", name="uq_candidates_task_key"),
        CheckConstraint(_in("origin", ("dataset", "submitted")), name="ck_candidates_origin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_key: Mapped[str] = mapped_column(String(80), nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    code_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    origin: Mapped[str] = mapped_column(String(12), nullable=False, default="dataset")
    submitted_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    task: Mapped[Task] = relationship(back_populates="candidates")
    identity: Mapped[CandidateIdentity | None] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", uselist=False, lazy="raise"
    )


class CandidateIdentity(TimestampMixin, Base):
    """Who/what produced a candidate. Never exposed to the review workspace."""

    __tablename__ = "candidate_identities"

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_solutions.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    expected_outcome: Mapped[str | None] = mapped_column(Text)
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str | None] = mapped_column(String(200))

    candidate: Mapped[CandidateSolution] = relationship(back_populates="identity")


class BenchmarkRun(TimestampMixin, Base):
    __tablename__ = "benchmark_runs"
    __table_args__ = (
        CheckConstraint(_in("status", RUN_STATUSES), name="ck_runs_status"),
        Index("ix_runs_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="queued")
    executor: Mapped[str] = mapped_column(String(20), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    progress: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    environment: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(120))

    evaluations: Mapped[list[CandidateEvaluation]] = relationship(back_populates="run", cascade="all, delete-orphan")


class CandidateEvaluation(TimestampMixin, Base):
    __tablename__ = "candidate_evaluations"
    __table_args__ = (
        UniqueConstraint("run_id", "task_id", "candidate_id", name="uq_evaluations_run_task_candidate"),
        CheckConstraint("tier IS NULL OR " + _in("tier", TIERS), name="ck_evaluations_tier"),
        Index("ix_evaluations_run_task", "run_id", "task_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("benchmark_runs.id", ondelete="CASCADE"), nullable=False)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidate_solutions.id", ondelete="CASCADE"), index=True
    )
    is_reference: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    candidate_key: Mapped[str] = mapped_column(String(80), nullable=False)
    code_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    structure: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    counts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    coverage: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    execution: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    limitations: Mapped[list[Any]] = mapped_column(JSON, default=list)
    performance_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    static_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    static_tools: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Scoring output (null for the reference row).
    tier: Mapped[str | None] = mapped_column(String(20))
    tier_reason: Mapped[str | None] = mapped_column(Text)
    composite: Mapped[float | None] = mapped_column(Float)
    rank: Mapped[int | None] = mapped_column(Integer)
    components: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    explanation: Mapped[list[Any]] = mapped_column(JSON, default=list)
    scoring_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Full engine record, kept so a run can be re-scored (e.g. after human reviews arrive)
    # without re-executing anything.
    engine_record: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    run: Mapped[BenchmarkRun] = relationship(back_populates="evaluations")
    task: Mapped[Task] = relationship()
    candidate: Mapped[CandidateSolution | None] = relationship()
    test_results: Mapped[list[TestResult]] = relationship(
        back_populates="evaluation", cascade="all, delete-orphan", order_by="TestResult.position"
    )
    performance_results: Mapped[list[PerformanceResult]] = relationship(
        back_populates="evaluation", cascade="all, delete-orphan", order_by="PerformanceResult.size"
    )
    static_results: Mapped[list[StaticAnalysisResult]] = relationship(
        back_populates="evaluation", cascade="all, delete-orphan"
    )


class TestResult(TimestampMixin, Base):
    __tablename__ = "test_results"
    __table_args__ = (Index("ix_test_results_eval_status", "evaluation_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_evaluations.id", ondelete="CASCADE"), nullable=False
    )
    test_case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("test_cases.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    case_key: Mapped[str] = mapped_column(String(120), nullable=False)
    visibility: Mapped[str] = mapped_column(String(10), nullable=False)
    critical: Mapped[bool] = mapped_column(Boolean, nullable=False)
    tags: Mapped[list[Any]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    input_display: Mapped[str] = mapped_column(Text, nullable=False)
    expected_display: Mapped[str | None] = mapped_column(Text)
    actual_display: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    error_type: Mapped[str | None] = mapped_column(String(120))
    error_message: Mapped[str | None] = mapped_column(Text)
    error_line: Mapped[int | None] = mapped_column(Integer)
    traceback: Mapped[str | None] = mapped_column(Text)
    stdout: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[float | None] = mapped_column(Float)
    peak_memory_bytes: Mapped[int | None] = mapped_column(Integer)

    evaluation: Mapped[CandidateEvaluation] = relationship(back_populates="test_results")


class PerformanceResult(TimestampMixin, Base):
    __tablename__ = "performance_results"
    __table_args__ = (UniqueConstraint("evaluation_id", "workload_key", name="uq_perf_eval_workload"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_evaluations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    workload_key: Mapped[str] = mapped_column(String(80), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    timings_ms: Mapped[list[Any]] = mapped_column(JSON, default=list)
    median_ms: Mapped[float | None] = mapped_column(Float)
    peak_memory_bytes: Mapped[int | None] = mapped_column(Integer)
    output_verified: Mapped[bool | None] = mapped_column(Boolean)
    verification_note: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)

    evaluation: Mapped[CandidateEvaluation] = relationship(back_populates="performance_results")


class StaticAnalysisResult(TimestampMixin, Base):
    __tablename__ = "static_analysis_results"
    __table_args__ = (Index("ix_static_eval_tool", "evaluation_id", "tool"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_evaluations.id", ondelete="CASCADE"), nullable=False
    )
    tool: Mapped[str] = mapped_column(String(20), nullable=False)
    rule: Mapped[str] = mapped_column(String(80), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    file: Mapped[str] = mapped_column(String(120), nullable=False, default="candidate.py")
    line: Mapped[int | None] = mapped_column(Integer)
    column: Mapped[int | None] = mapped_column(Integer)

    evaluation: Mapped[CandidateEvaluation] = relationship(back_populates="static_results")


class HumanReview(TimestampMixin, Base):
    __tablename__ = "human_reviews"
    __table_args__ = (UniqueConstraint("candidate_id", "reviewer_id", name="uq_reviews_candidate_reviewer"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_solutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    blind_label: Mapped[str] = mapped_column(String(40), nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(10), nullable=False)
    overall_comment: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[int] = mapped_column(Integer, nullable=False)
    time_spent_s: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    scores: Mapped[list[ReviewScore]] = relationship(back_populates="review", cascade="all, delete-orphan")


class ReviewScore(Base):
    __tablename__ = "review_scores"
    __table_args__ = (
        UniqueConstraint("review_id", "criterion", name="uq_review_scores_criterion"),
        CheckConstraint("score BETWEEN 1 AND 5", name="ck_review_scores_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("human_reviews.id", ondelete="CASCADE"), nullable=False)
    criterion: Mapped[str] = mapped_column(String(40), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    justification: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text)

    review: Mapped[HumanReview] = relationship(back_populates="scores")


class PairwiseComparison(TimestampMixin, Base):
    __tablename__ = "pairwise_comparisons"
    __table_args__ = (
        UniqueConstraint("reviewer_id", "candidate_a_id", "candidate_b_id", name="uq_pairwise_reviewer_pair"),
        CheckConstraint(_in("choice", PAIRWISE), name="ck_pairwise_choice"),
        CheckConstraint("candidate_a_id <> candidate_b_id", name="ck_pairwise_distinct"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_a_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_solutions.id", ondelete="CASCADE"), nullable=False
    )
    candidate_b_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidate_solutions.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    label_a: Mapped[str] = mapped_column(String(40), nullable=False)
    label_b: Mapped[str] = mapped_column(String(40), nullable=False)
    choice: Mapped[str] = mapped_column(String(24), nullable=False)
    justification: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[int] = mapped_column(Integer, nullable=False)


class EvaluationReport(TimestampMixin, Base):
    __tablename__ = "evaluation_reports"
    __table_args__ = (CheckConstraint(_in("format", REPORT_FORMATS), name="ck_reports_format"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("benchmark_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    format: Mapped[str] = mapped_column(String(8), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
