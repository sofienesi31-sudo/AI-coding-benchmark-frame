"""The eight-criterion human review rubric.

Each criterion is scored 1-5 against written anchors. A justification is required for
every score; evidence (test ids, line numbers, reasoning about inputs) is optional but
encouraged. Human judgments are stored separately from automated evidence and are
never merged into test results.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

CriterionId = Literal[
    "correctness",
    "edge_cases",
    "error_handling",
    "efficiency",
    "readability",
    "maintainability",
    "idiomatic_python",
    "robustness_safety",
]

PairwiseChoice = Literal["a_better", "b_better", "equivalent", "both_poor", "insufficient_evidence"]
PAIRWISE_CHOICES: tuple[str, ...] = ("a_better", "b_better", "equivalent", "both_poor", "insufficient_evidence")


class Criterion(BaseModel):
    id: CriterionId
    name: str
    question: str
    anchors: dict[int, str]


RUBRIC_VERSION = "1.0"

RUBRIC: list[Criterion] = [
    Criterion(
        id="correctness",
        name="Functional correctness",
        question="Does the code do what the specification asks, for all valid inputs?",
        anchors={
            1: "Wrong for typical inputs, or does not implement the specified behaviour.",
            2: "Works for some typical inputs; a common case is wrong.",
            3: "Correct for typical inputs; at least one specified case is wrong.",
            4: "Correct for everything specified; a minor ambiguity is handled questionably.",
            5: "Correct for every specified case, with no reasonable input producing a wrong result.",
        },
    ),
    Criterion(
        id="edge_cases",
        name="Edge-case handling",
        question="Are boundaries handled: empty, single, duplicates, negatives, extremes, unicode?",
        anchors={
            1: "Breaks on basic boundaries such as empty input.",
            2: "Handles a few boundaries by accident rather than design.",
            3: "Handles the obvious boundaries; misses subtler ones.",
            4: "Handles nearly all boundaries deliberately.",
            5: "Every relevant boundary is handled deliberately and would survive new tests.",
        },
    ),
    Criterion(
        id="error_handling",
        name="Error handling",
        question="Are invalid inputs rejected with the specified exceptions, and are errors never swallowed?",
        anchors={
            1: "Errors are swallowed (bare except) or invalid input produces silent wrong output.",
            2: "Some validation, but wrong exception types or misleading behaviour.",
            3: "Specified errors raised; exception scope is broader than needed.",
            4: "Correct, narrowly scoped handling with one minor gap.",
            5: "Exactly the specified errors, narrowly caught, with helpful messages.",
        },
    ),
    Criterion(
        id="efficiency",
        name="Algorithmic efficiency",
        question="Is the time/space complexity appropriate for the stated constraints?",
        anchors={
            1: "Complexity class is clearly worse than needed and fails stated input sizes.",
            2: "Worse complexity class; acceptable only for small inputs.",
            3: "Appropriate complexity class with notable constant-factor waste.",
            4: "Appropriate complexity with minor inefficiencies.",
            5: "Optimal or near-optimal for the constraints, with no wasted work.",
        },
    ),
    Criterion(
        id="readability",
        name="Readability",
        question="Can another engineer understand the code quickly?",
        anchors={
            1: "Hard to follow: cryptic names, dense one-liners, misleading structure.",
            2: "Understandable with effort.",
            3: "Clear overall; some names or blocks need a second read.",
            4: "Clear and well named; intent is obvious.",
            5: "Reads like a specification of the algorithm.",
        },
    ),
    Criterion(
        id="maintainability",
        name="Maintainability",
        question="Would the code be easy to change safely (structure, duplication, hidden coupling)?",
        anchors={
            1: "Duplicated logic, global state or hidden coupling make changes risky.",
            2: "Changes would require touching several unrelated places.",
            3: "Reasonable structure with some duplication or long functions.",
            4: "Well structured with small, focused units.",
            5: "Structure makes the likely changes easy and safe.",
        },
    ),
    Criterion(
        id="idiomatic_python",
        name="Idiomatic Python",
        question="Does the code use the language and standard library well?",
        anchors={
            1: "Fights the language (manual index juggling, reimplements built-ins badly).",
            2: "Mostly non-idiomatic.",
            3: "Mix of idiomatic and non-idiomatic constructs.",
            4: "Idiomatic with small exceptions.",
            5: "Uses the right built-ins and standard-library tools naturally.",
        },
    ),
    Criterion(
        id="robustness_safety",
        name="Robustness and safety",
        question="Is the code free of unsafe practices (mutable defaults, shared state, eval, resource leaks)?",
        anchors={
            1: "Contains an unsafe practice that can corrupt state or execute untrusted input.",
            2: "A latent hazard (e.g. mutable default) that callers could trigger.",
            3: "No hazards found, but resources or state are handled carelessly.",
            4: "Safe; minor robustness nit.",
            5: "Safe and robust: resources closed, no shared mutable state, inputs not trusted blindly.",
        },
    ),
]

CRITERIA: dict[str, Criterion] = {c.id: c for c in RUBRIC}
MIN_JUSTIFICATION_CHARS = 10


class CriterionScore(BaseModel):
    criterion: CriterionId
    score: int = Field(ge=1, le=5)
    justification: str
    evidence: str | None = None

    @field_validator("justification")
    @classmethod
    def _justified(cls, v: str) -> str:
        if len(v.strip()) < MIN_JUSTIFICATION_CHARS:
            raise ValueError(f"justification must be at least {MIN_JUSTIFICATION_CHARS} characters")
        return v.strip()


class ReviewSubmission(BaseModel):
    """One reviewer's scores for one (blinded) candidate. Every criterion is required."""

    scores: list[CriterionScore]
    overall_comment: str | None = None
    confidence: int = Field(default=3, ge=1, le=5)
    time_spent_s: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _complete(self) -> ReviewSubmission:
        ids = [s.criterion for s in self.scores]
        missing = sorted(set(CRITERIA) - set(ids))
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if missing:
            raise ValueError(f"missing criteria: {missing}")
        if dupes:
            raise ValueError(f"duplicate criteria: {dupes}")
        return self


class PairwiseSubmission(BaseModel):
    choice: PairwiseChoice
    justification: str
    confidence: int = Field(default=3, ge=1, le=5)

    @field_validator("justification")
    @classmethod
    def _justified(cls, v: str) -> str:
        if len(v.strip()) < MIN_JUSTIFICATION_CHARS:
            raise ValueError(f"justification must be at least {MIN_JUSTIFICATION_CHARS} characters")
        return v.strip()


def rubric_as_dict() -> dict[str, object]:
    return {
        "version": RUBRIC_VERSION,
        "criteria": [c.model_dump() for c in RUBRIC],
        "pairwise_choices": list(PAIRWISE_CHOICES),
    }
