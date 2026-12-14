"""Aggregate human reviews and pairwise judgments.

Agreement statistics are reported next to every mean, so a score based on one
reviewer, or on reviewers who disagree, is visibly weaker evidence.
"""

from __future__ import annotations

import itertools
import statistics
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from aicb.review.rubric import CRITERIA


def summarize_reviews(reviews: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Summarise reviews of one candidate.

    Each review is ``{"reviewer_id": str, "scores": {criterion: int}}``.
    """
    reviews = list(reviews)
    per_criterion: dict[str, dict[str, Any]] = {}
    for cid in CRITERIA:
        values = [r["scores"][cid] for r in reviews if cid in r["scores"]]
        if not values:
            continue
        per_criterion[cid] = {
            "mean": round(statistics.fmean(values), 3),
            "stdev": round(statistics.stdev(values), 3) if len(values) > 1 else None,
            "min": min(values),
            "max": max(values),
            "n": len(values),
        }
    overall = [statistics.fmean(r["scores"].values()) for r in reviews if r["scores"]]
    return {
        "n_reviews": len(reviews),
        "reviewers": sorted({r["reviewer_id"] for r in reviews}),
        "overall_mean": round(statistics.fmean(overall), 3) if overall else None,
        "per_criterion": per_criterion,
        "agreement": agreement(reviews),
    }


def agreement(reviews: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pairwise reviewer agreement on shared criteria.

    * ``exact``: share of (reviewer pair, criterion) scores that are identical.
    * ``within_one``: share that differ by at most one point.
    * ``mean_abs_diff``: mean absolute difference.
    """
    if len(reviews) < 2:
        return None
    diffs = []
    for a, b in itertools.combinations(reviews, 2):
        for cid in set(a["scores"]) & set(b["scores"]):
            diffs.append(abs(a["scores"][cid] - b["scores"][cid]))
    if not diffs:
        return None
    return {
        "pairs_compared": len(diffs),
        "exact": round(sum(d == 0 for d in diffs) / len(diffs), 3),
        "within_one": round(sum(d <= 1 for d in diffs) / len(diffs), 3),
        "mean_abs_diff": round(statistics.fmean(diffs), 3),
    }


def summarize_pairwise(judgments: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per-candidate win/loss/tie counts from ``{"a": id, "b": id, "choice": str}``."""
    table: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for j in judgments:
        a, b, choice = j["a"], j["b"], j["choice"]
        table[a]["comparisons"] += 1
        table[b]["comparisons"] += 1
        if choice == "a_better":
            table[a]["wins"] += 1
            table[b]["losses"] += 1
        elif choice == "b_better":
            table[b]["wins"] += 1
            table[a]["losses"] += 1
        elif choice == "equivalent":
            table[a]["ties"] += 1
            table[b]["ties"] += 1
        elif choice == "both_poor":
            table[a]["both_poor"] += 1
            table[b]["both_poor"] += 1
        else:
            table[a]["insufficient_evidence"] += 1
            table[b]["insufficient_evidence"] += 1
    out: dict[str, dict[str, Any]] = {}
    for cid, row in table.items():
        decided = row["wins"] + row["losses"] + row["ties"]
        out[cid] = {
            **{
                k: row.get(k, 0)
                for k in ("comparisons", "wins", "losses", "ties", "both_poor", "insufficient_evidence")
            },
            "win_rate": round((row["wins"] + 0.5 * row["ties"]) / decided, 3) if decided else None,
        }
    return out
