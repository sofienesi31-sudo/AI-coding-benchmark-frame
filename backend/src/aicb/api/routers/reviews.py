"""Blind human review workspace and review summaries.

Reviewers address candidates only by blind label ("Solution B"). The label -> candidate
mapping is computed server-side per reviewer and never returned to them.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from aicb.api.deps import CurrentUser, Db, Page, ReviewerUser, ViewerOrAdmin, paginate
from aicb.api.errors import ApiError
from aicb.api.routers.tasks import get_task, resolve_version
from aicb.config import get_settings
from aicb.db.models import (
    CandidateIdentity,
    CandidateSolution,
    HumanReview,
    PairwiseComparison,
    ReviewScore,
    Task,
    User,
)
from aicb.review.aggregate import summarize_pairwise, summarize_reviews
from aicb.review.blinding import blind_labels, pairwise_schedule
from aicb.review.rubric import RUBRIC_VERSION, PairwiseSubmission, ReviewSubmission, rubric_as_dict


def _pairs(result: Any) -> dict[Any, Any]:
    return {row[0]: row[1] for row in result}


router = APIRouter(tags=["reviews"])


def _labels(db: Session, task: Task, reviewer: User) -> dict[str, CandidateSolution]:
    cands = {str(c.id): c for c in db.scalars(select(CandidateSolution).where(CandidateSolution.task_id == task.id))}
    mapping = blind_labels(task.task_key, str(reviewer.id), list(cands), get_settings().effective_blinding_salt())
    return {label: cands[cid] for label, cid in mapping.items()}


def _resolve(labels: dict[str, CandidateSolution], label: str) -> CandidateSolution:
    if label not in labels:
        raise ApiError(404, "not_found", f"unknown label {label!r} for this task")
    return labels[label]


@router.get("/reviews/rubric")
def rubric(_: CurrentUser) -> dict[str, Any]:
    return rubric_as_dict()


@router.get("/reviews/queue")
def queue(db: Db, user: ReviewerUser, page: Page, category: str | None = None) -> dict[str, Any]:
    v = resolve_version(db, None)
    query = select(Task).where(Task.dataset_version_id == v.id).order_by(Task.task_key)
    if category:
        query = query.where(Task.category == category)
    mine = _pairs(
        db.execute(
            select(CandidateSolution.task_id, func.count(HumanReview.id))
            .join(HumanReview, HumanReview.candidate_id == CandidateSolution.id)
            .where(HumanReview.reviewer_id == user.id)
            .group_by(CandidateSolution.task_id)
        ).all()
    )
    totals = _pairs(
        db.execute(select(CandidateSolution.task_id, func.count()).group_by(CandidateSolution.task_id)).all()
    )
    return paginate(
        db,
        query,
        page,
        lambda t: {
            "task_key": t.task_key,
            "title": t.title,
            "category": t.category,
            "difficulty": t.difficulty,
            "candidates": totals.get(t.id, 0),
            "reviewed_by_me": mine.get(t.id, 0),
        },
    )


@router.get("/reviews/tasks/{task_key}")
def workspace(db: Db, user: ReviewerUser, task_key: str) -> dict[str, Any]:
    task = get_task(db, task_key)
    labels = _labels(db, task, user)
    my_reviews = {
        r.candidate_id: r
        for r in db.scalars(
            select(HumanReview)
            .where(HumanReview.reviewer_id == user.id, HumanReview.candidate_id.in_([c.id for c in labels.values()]))
            .options(selectinload(HumanReview.scores))
        )
    }
    c = task.compiled
    return {
        "task": {
            "task_key": task.task_key,
            "title": task.title,
            "description": task.description,
            "input_spec": c["input_spec"],
            "output_spec": c["output_spec"],
            "constraints": c["constraints"],
            "expected_behavior": c["expected_behavior"],
            "difficulty": task.difficulty,
            "entry_point": c["invocation"]["entry_point"],
        },
        "rubric_version": RUBRIC_VERSION,
        "candidates": [
            {
                "label": label,
                "code": cand.code,
                "my_review": _review_out(my_reviews[cand.id]) if cand.id in my_reviews else None,
            }
            for label, cand in labels.items()
        ],
        "blinding": "Labels are shuffled per reviewer. Candidate names, origins and automated results are hidden.",
    }


def _review_out(r: HumanReview) -> dict[str, Any]:
    return {
        "blind_label": r.blind_label,
        "confidence": r.confidence,
        "overall_comment": r.overall_comment,
        "time_spent_s": r.time_spent_s,
        "rubric_version": r.rubric_version,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        "scores": [
            {"criterion": s.criterion, "score": s.score, "justification": s.justification, "evidence": s.evidence}
            for s in r.scores
        ],
    }


@router.put("/reviews/tasks/{task_key}/candidates/{label}")
def submit_review(db: Db, user: ReviewerUser, task_key: str, label: str, body: ReviewSubmission) -> dict[str, Any]:
    task = get_task(db, task_key)
    cand = _resolve(_labels(db, task, user), label)
    review = db.scalar(
        select(HumanReview)
        .where(HumanReview.candidate_id == cand.id, HumanReview.reviewer_id == user.id)
        .options(selectinload(HumanReview.scores))
    )
    if review is None:
        review = HumanReview(
            candidate_id=cand.id,
            reviewer_id=user.id,
            blind_label=label,
            rubric_version=RUBRIC_VERSION,
            confidence=body.confidence,
        )
        db.add(review)
    review.overall_comment = body.overall_comment
    review.confidence = body.confidence
    review.time_spent_s = body.time_spent_s
    review.rubric_version = RUBRIC_VERSION
    review.scores.clear()
    db.flush()
    for s in body.scores:
        review.scores.append(
            ReviewScore(criterion=s.criterion, score=s.score, justification=s.justification, evidence=s.evidence)
        )
    db.commit()
    return _review_out(review)


@router.get("/reviews/tasks/{task_key}/pairs")
def pairs(db: Db, user: ReviewerUser, task_key: str) -> dict[str, Any]:
    task = get_task(db, task_key)
    labels = _labels(db, task, user)
    by_id = {str(c.id): label for label, c in labels.items()}
    schedule = pairwise_schedule(task.task_key, str(user.id), list(by_id), get_settings().effective_blinding_salt())
    done = {
        (str(p.candidate_a_id), str(p.candidate_b_id)): p
        for p in db.scalars(
            select(PairwiseComparison).where(
                PairwiseComparison.reviewer_id == user.id, PairwiseComparison.task_id == task.id
            )
        )
    }
    return {
        "task_key": task.task_key,
        "pairs": [
            {
                "label_a": by_id[a],
                "label_b": by_id[b],
                "my_choice": done[(a, b)].choice if (a, b) in done else None,
                "my_justification": done[(a, b)].justification if (a, b) in done else None,
            }
            for a, b in schedule
        ],
    }


class PairIn(PairwiseSubmission):
    label_a: str
    label_b: str


@router.put("/reviews/tasks/{task_key}/pairs")
def submit_pair(db: Db, user: ReviewerUser, task_key: str, body: PairIn) -> dict[str, Any]:
    task = get_task(db, task_key)
    labels = _labels(db, task, user)
    a, b = _resolve(labels, body.label_a), _resolve(labels, body.label_b)
    schedule = set(
        pairwise_schedule(
            task.task_key, str(user.id), [str(c.id) for c in labels.values()], get_settings().effective_blinding_salt()
        )
    )
    if (str(a.id), str(b.id)) not in schedule:
        raise ApiError(422, "invalid_pair", "pair must be submitted in the orientation it was presented")
    row = db.scalar(
        select(PairwiseComparison).where(
            PairwiseComparison.reviewer_id == user.id,
            PairwiseComparison.candidate_a_id == a.id,
            PairwiseComparison.candidate_b_id == b.id,
        )
    )
    if row is None:
        row = PairwiseComparison(
            task_id=task.id,
            candidate_a_id=a.id,
            candidate_b_id=b.id,
            reviewer_id=user.id,
            label_a=body.label_a,
            label_b=body.label_b,
            choice=body.choice,
            justification=body.justification,
            confidence=body.confidence,
        )
        db.add(row)
    else:
        row.choice, row.justification, row.confidence = body.choice, body.justification, body.confidence
    db.commit()
    return {"label_a": body.label_a, "label_b": body.label_b, "choice": row.choice}


@router.get("/reviews/summary/{task_key}")
def summary(db: Db, _: ViewerOrAdmin, task_key: str) -> dict[str, Any]:
    """Unblinded aggregate: identities are joined only here, for admins and viewers."""
    task = get_task(db, task_key)
    cands = list(db.scalars(select(CandidateSolution).where(CandidateSolution.task_id == task.id)))
    idents = {
        i.candidate_id: i
        for i in db.scalars(select(CandidateIdentity).where(CandidateIdentity.candidate_id.in_([c.id for c in cands])))
    }
    reviews = db.scalars(
        select(HumanReview)
        .where(HumanReview.candidate_id.in_([c.id for c in cands]))
        .options(selectinload(HumanReview.scores))
    ).all()
    grouped: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for r in reviews:
        grouped.setdefault(r.candidate_id, []).append(
            {"reviewer_id": str(r.reviewer_id), "scores": {s.criterion: s.score for s in r.scores}}
        )
    pair_rows = db.scalars(select(PairwiseComparison).where(PairwiseComparison.task_id == task.id)).all()
    pair_summary = summarize_pairwise(
        [{"a": str(p.candidate_a_id), "b": str(p.candidate_b_id), "choice": p.choice} for p in pair_rows]
    )
    return {
        "task_key": task.task_key,
        "candidates": [
            {
                "candidate_id": str(c.id),
                "candidate_key": c.candidate_key,
                "kind": idents[c.id].kind if c.id in idents else None,
                "reviews": summarize_reviews(grouped.get(c.id, [])),
                "pairwise": pair_summary.get(str(c.id)),
            }
            for c in sorted(cands, key=lambda c: c.candidate_key)
        ],
        "pairwise_judgments": len(pair_rows),
    }
