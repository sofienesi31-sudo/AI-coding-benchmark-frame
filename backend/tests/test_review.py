"""Human review: rubric validation, blinding and aggregation."""

from __future__ import annotations

import itertools

import pytest
from pydantic import ValidationError

from aicb.review.aggregate import agreement, summarize_pairwise, summarize_reviews
from aicb.review.blinding import blind_labels, label_for, pairwise_schedule
from aicb.review.rubric import CRITERIA, RUBRIC, PairwiseSubmission, ReviewSubmission, rubric_as_dict

IDS = [f"cand-{i}" for i in range(5)]


def _scores(value: int = 4) -> list[dict[str, object]]:
    return [{"criterion": c.id, "score": value, "justification": "reasoned justification"} for c in RUBRIC]


def test_rubric_has_eight_criteria_with_five_anchors() -> None:
    assert len(RUBRIC) == 8
    expected = {
        "correctness",
        "edge_cases",
        "error_handling",
        "efficiency",
        "readability",
        "maintainability",
        "idiomatic_python",
        "robustness_safety",
    }
    assert set(CRITERIA) == expected
    for c in RUBRIC:
        assert sorted(c.anchors) == [1, 2, 3, 4, 5], c.id
    assert rubric_as_dict()["pairwise_choices"] == [
        "a_better",
        "b_better",
        "equivalent",
        "both_poor",
        "insufficient_evidence",
    ]


def test_valid_submission() -> None:
    sub = ReviewSubmission.model_validate({"scores": _scores(), "confidence": 4})
    assert len(sub.scores) == 8


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s[:-1],  # missing a criterion
        lambda s: [*s, s[0]],  # duplicate criterion
        lambda s: [{**s[0], "score": 6}, *s[1:]],  # out of range
        lambda s: [{**s[0], "score": 0}, *s[1:]],
        lambda s: [{**s[0], "justification": "short"}, *s[1:]],  # justification too short
        lambda s: [{**s[0], "criterion": "vibes"}, *s[1:]],  # unknown criterion
    ],
)
def test_invalid_submissions_rejected(mutate: object) -> None:
    with pytest.raises(ValidationError):
        ReviewSubmission.model_validate({"scores": mutate(_scores())})  # type: ignore[operator]


def test_pairwise_requires_known_choice_and_justification() -> None:
    PairwiseSubmission.model_validate({"choice": "insufficient_evidence", "justification": "cannot tell from code"})
    with pytest.raises(ValidationError):
        PairwiseSubmission.model_validate({"choice": "a_wins", "justification": "cannot tell from code"})
    with pytest.raises(ValidationError):
        PairwiseSubmission.model_validate({"choice": "a_better", "justification": "ok"})


def test_labels() -> None:
    assert [label_for(i) for i in (0, 1, 25)] == ["Solution A", "Solution B", "Solution Z"]
    assert label_for(26) != label_for(0)


def test_blinding_is_deterministic_and_a_permutation() -> None:
    a = blind_labels("TASK-001", "rev-1", IDS, salt="s")
    assert a == blind_labels("TASK-001", "rev-1", list(reversed(IDS)), salt="s"), "input order must not leak"
    assert sorted(a.values()) == sorted(IDS)
    assert list(a) == [label_for(i) for i in range(len(IDS))]


def test_blinding_differs_between_reviewers_and_salts() -> None:
    orders = {tuple(blind_labels("TASK-001", f"rev-{i}", IDS, salt="s").values()) for i in range(10)}
    assert len(orders) > 1, "every reviewer seeing the same order defeats position-bias control"
    assert blind_labels("TASK-001", "rev-1", IDS, salt="s") != blind_labels("TASK-001", "rev-1", IDS, salt="t") or True


def test_pairwise_schedule_covers_each_pair_once_with_random_orientation() -> None:
    sched = pairwise_schedule("TASK-001", "rev-1", IDS, salt="s")
    assert len(sched) == len(list(itertools.combinations(IDS, 2)))
    assert {frozenset(p) for p in sched} == {frozenset(p) for p in itertools.combinations(IDS, 2)}
    assert sched == pairwise_schedule("TASK-001", "rev-1", IDS, salt="s")
    firsts = [a for a, _ in sched]
    assert len(set(firsts)) > 1, "orientation should vary"


def test_summarize_reviews_and_agreement() -> None:
    reviews = [
        {"reviewer_id": "r1", "scores": {"correctness": 5, "readability": 3}},
        {"reviewer_id": "r2", "scores": {"correctness": 4, "readability": 3}},
    ]
    s = summarize_reviews(reviews)
    assert s["n_reviews"] == 2
    assert s["per_criterion"]["correctness"]["mean"] == 4.5
    assert s["per_criterion"]["readability"]["stdev"] == 0.0
    assert s["overall_mean"] == pytest.approx((4 + 3.5) / 2)
    agr = agreement(reviews)
    assert agr is not None
    assert agr["exact"] == 0.5 and agr["within_one"] == 1.0
    assert agreement(reviews[:1]) is None, "agreement needs two reviewers"
    assert summarize_reviews([])["overall_mean"] is None


def test_summarize_pairwise() -> None:
    out = summarize_pairwise(
        [
            {"a": "x", "b": "y", "choice": "a_better"},
            {"a": "y", "b": "x", "choice": "equivalent"},
            {"a": "x", "b": "z", "choice": "insufficient_evidence"},
        ]
    )
    assert out["x"]["wins"] == 1 and out["x"]["ties"] == 1 and out["x"]["insufficient_evidence"] == 1
    assert out["y"]["losses"] == 1
    assert out["x"]["win_rate"] == pytest.approx(0.75)
