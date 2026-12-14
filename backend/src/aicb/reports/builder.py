"""Build JSON, CSV and HTML reports for a benchmark run from stored results only.

Every number in a report is read from the database rows written by the run; nothing is
recomputed, estimated or filled in. Missing evidence is shown as missing.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from aicb import __version__
from aicb.db.models import (
    BenchmarkRun,
    CandidateEvaluation,
    CandidateIdentity,
    DatasetVersion,
    EvaluationReport,
    Task,
)

TEMPLATES = Path(__file__).parent / "templates"
FLAWED = {"edge_case_bug", "incorrect_assumption", "poor_error_handling"}

CSV_COLUMNS = [
    "run_id",
    "dataset_version",
    "task_key",
    "task_title",
    "category",
    "difficulty",
    "candidate_key",
    "candidate_kind",
    "rank",
    "tier",
    "composite",
    "correctness",
    "performance",
    "memory",
    "static_quality",
    "coverage",
    "human_review",
    "tests_passed",
    "tests_total",
    "critical_failed",
    "public_passed",
    "hidden_passed",
    "time_growth_exponent",
    "largest_size_median_ms",
    "static_errors",
    "static_warnings",
    "static_style",
    "status",
    "tier_reason",
]


def collect(session: Session, run: BenchmarkRun) -> dict[str, Any]:
    rows = session.scalars(
        select(CandidateEvaluation)
        .where(CandidateEvaluation.run_id == run.id)
        .options(
            selectinload(CandidateEvaluation.performance_results),
            selectinload(CandidateEvaluation.static_results),
            selectinload(CandidateEvaluation.test_results),
        )
    ).all()
    tasks = {t.id: t for t in session.scalars(select(Task).where(Task.id.in_({r.task_id for r in rows})))}
    cand_ids = [r.candidate_id for r in rows if r.candidate_id]
    identities = {
        i.candidate_id: i
        for i in session.scalars(select(CandidateIdentity).where(CandidateIdentity.candidate_id.in_(cand_ids)))
    }
    version = session.get(DatasetVersion, run.dataset_version_id)

    by_task: dict[str, dict[str, Any]] = {}
    for r in sorted(rows, key=lambda r: (tasks[r.task_id].task_key, r.is_reference is False, r.rank or 0)):
        t = tasks[r.task_id]
        entry = by_task.setdefault(
            t.task_key,
            {
                "task_key": t.task_key,
                "title": t.title,
                "category": t.category,
                "subcategory": t.subcategory,
                "difficulty": t.difficulty,
                "reference": None,
                "candidates": [],
            },
        )
        record = _evaluation_record(r, identities.get(r.candidate_id) if r.candidate_id else None)
        if r.is_reference:
            entry["reference"] = record
        else:
            entry["candidates"].append(record)
    return {
        "report_schema": "aicb-report/1",
        "generated_at": datetime.now(UTC).isoformat(),
        "generator": f"aicb {__version__}",
        "run": {
            "id": str(run.id),
            "name": run.name,
            "status": run.status,
            "executor": run.executor,
            "config": run.config,
            "environment": run.environment,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "error": run.error,
        },
        "dataset": {"version": version.version, "content_sha256": version.content_sha256} if version else None,
        "summary": _summary(by_task),
        "tasks": list(by_task.values()),
        "methodology": {
            "tiers": ["all_passed", "partial", "critical_failure", "not_evaluable"],
            "note": (
                "Candidates are ranked by tier first; the composite score only orders candidates within "
                "a tier. Passing all tests is evidence on the tested inputs, not proof of correctness."
            ),
        },
    }


def _evaluation_record(r: CandidateEvaluation, ident: CandidateIdentity | None) -> dict[str, Any]:
    perf = sorted(r.performance_results, key=lambda p: p.size)
    static_counts = Counter(f.severity for f in r.static_results)
    largest_ok = next((p for p in reversed(perf) if p.status == "ok"), None)
    return {
        "candidate_key": r.candidate_key,
        "is_reference": r.is_reference,
        "identity": ({"kind": ident.kind, "title": ident.title, "synthetic": ident.synthetic} if ident else None),
        "status": r.status,
        "detail": r.detail,
        "rank": r.rank,
        "tier": r.tier,
        "tier_reason": r.tier_reason,
        "composite": r.composite,
        "components": {k: (v or {}).get("score") for k, v in (r.components or {}).items()},
        "explanation": r.explanation,
        "counts": r.counts,
        "coverage": r.coverage,
        "failed_tests": [
            {
                "case": t.case_key,
                "status": t.status,
                "critical": t.critical,
                "visibility": t.visibility,
                "reason": t.reason,
                "error_type": t.error_type,
            }
            for t in r.test_results
            if t.status != "passed"
        ],
        "performance": {
            "points": [
                {
                    "size": p.size,
                    "status": p.status,
                    "median_ms": p.median_ms,
                    "cv": (p.stats or {}).get("cv"),
                    "peak_memory_bytes": p.peak_memory_bytes,
                    "output_verified": p.output_verified,
                }
                for p in perf
            ],
            "growth": (r.performance_summary or {}).get("growth"),
            "memory_growth": (r.performance_summary or {}).get("memory_growth"),
            "largest_ok": ({"size": largest_ok.size, "median_ms": largest_ok.median_ms} if largest_ok else None),
        },
        "static": {
            "counts": dict(static_counts),
            "findings": [
                {"tool": f.tool, "rule": f.rule, "severity": f.severity, "line": f.line, "message": f.message}
                for f in r.static_results
            ],
            "metrics": {
                "max_cyclomatic": (r.static_metrics.get("cyclomatic") or {}).get("max"),
                "maintainability_index": r.static_metrics.get("maintainability_index"),
            },
        },
        "limitations": r.limitations,
    }


def _summary(by_task: dict[str, dict[str, Any]]) -> dict[str, Any]:
    tiers: Counter[str] = Counter()
    kind_tiers: dict[str, Counter[str]] = defaultdict(Counter)
    detected = flawed_total = 0
    for entry in by_task.values():
        for c in entry["candidates"]:
            tiers[c["tier"] or "unscored"] += 1
            kind = (c["identity"] or {}).get("kind", "unknown")
            kind_tiers[kind][c["tier"] or "unscored"] += 1
            if kind in FLAWED:
                flawed_total += 1
                detected += c["tier"] != "all_passed"
    return {
        "tasks": len(by_task),
        "candidates": sum(tiers.values()),
        "tiers": dict(tiers),
        "tiers_by_kind": {k: dict(v) for k, v in sorted(kind_tiers.items())},
        "flawed_candidates": flawed_total,
        "flawed_detected": detected,
        "flawed_detection_rate": round(detected / flawed_total, 4) if flawed_total else None,
        "detection_note": (
            "A flawed candidate counts as detected when it is not in the all_passed tier. "
            "This measures the test suite, using labels the dataset authors assigned."
        ),
    }


def to_csv(data: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for task in data["tasks"]:
        for c in task["candidates"]:
            comps = c["components"]
            growth = c["performance"]["growth"] or {}
            largest = c["performance"]["largest_ok"] or {}
            sc = c["static"]["counts"]
            writer.writerow(
                {
                    "run_id": data["run"]["id"],
                    "dataset_version": (data["dataset"] or {}).get("version"),
                    "task_key": task["task_key"],
                    "task_title": task["title"],
                    "category": task["category"],
                    "difficulty": task["difficulty"],
                    "candidate_key": c["candidate_key"],
                    "candidate_kind": (c["identity"] or {}).get("kind"),
                    "rank": c["rank"],
                    "tier": c["tier"],
                    "composite": c["composite"],
                    **{
                        k: comps.get(k)
                        for k in ("correctness", "performance", "memory", "static_quality", "coverage", "human_review")
                    },
                    "tests_passed": c["counts"].get("passed"),
                    "tests_total": c["counts"].get("total"),
                    "critical_failed": c["counts"].get("critical_failed"),
                    "public_passed": f"{c['counts'].get('public_passed')}/{c['counts'].get('public_total')}",
                    "hidden_passed": f"{c['counts'].get('hidden_passed')}/{c['counts'].get('hidden_total')}",
                    "time_growth_exponent": growth.get("exponent"),
                    "largest_size_median_ms": largest.get("median_ms"),
                    "static_errors": sc.get("error", 0),
                    "static_warnings": sc.get("warning", 0),
                    "static_style": sc.get("style", 0),
                    "status": c["status"],
                    "tier_reason": c["tier_reason"],
                }
            )
    return buf.getvalue()


def to_html(data: dict[str, Any]) -> str:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))
    env.filters["fmt"] = lambda v, d=1: "—" if v is None else (f"{v:.{d}f}" if isinstance(v, float) else str(v))
    return env.get_template("report.html.j2").render(data=data)


def build_report(session: Session, run: BenchmarkRun, fmt: str, user_id: Any = None) -> EvaluationReport:
    data = collect(session, run)
    if fmt == "json":
        content = json.dumps(data, indent=1, ensure_ascii=False, default=str)
    elif fmt == "csv":
        content = to_csv(data)
    elif fmt == "html":
        content = to_html(data)
    else:
        raise ValueError(f"unknown report format {fmt!r}")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    report = EvaluationReport(
        run_id=run.id,
        format=fmt,
        filename=f"aicb-run-{str(run.id)[:8]}-{stamp}.{fmt}",
        content=content,
        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
        size_bytes=len(content.encode()),
        created_by_id=user_id,
    )
    session.add(report)
    session.commit()
    return report
