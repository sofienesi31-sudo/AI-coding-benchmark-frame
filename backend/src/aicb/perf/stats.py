"""Statistics over repeated timing measurements and an empirical growth estimate.

The growth estimate is a least-squares fit of log(median time) against log(n). It is
an *empirical exponent over the measured range*, not a Big-O proof: constant factors,
caches, the garbage collector and input structure all bend the curve. Reports always
show the fit quality (R^2) and the points used.
"""

from __future__ import annotations

import math
import statistics
from typing import Any

# Timings below this are dominated by call overhead and timer resolution.
MIN_RELIABLE_MS = 0.05


def summarize(timings_ms: list[float]) -> dict[str, Any]:
    if not timings_ms:
        return {"repeats": 0}
    ordered = sorted(timings_ms)
    median = statistics.median(ordered)
    mean = statistics.fmean(ordered)
    stdev = statistics.stdev(ordered) if len(ordered) > 1 else 0.0
    q1, q3 = (
        (statistics.quantiles(ordered, n=4)[0], statistics.quantiles(ordered, n=4)[2])
        if len(ordered) >= 4
        else (ordered[0], ordered[-1])
    )
    return {
        "repeats": len(ordered),
        "median_ms": median,
        "mean_ms": mean,
        "min_ms": ordered[0],
        "max_ms": ordered[-1],
        "stdev_ms": stdev,
        "iqr_ms": q3 - q1,
        "cv": (stdev / mean) if mean > 0 else None,
        "noisy": bool(mean > 0 and stdev / mean > 0.25),
        "below_resolution": median < MIN_RELIABLE_MS,
    }


def growth_label(exponent: float) -> str:
    if exponent < 0.25:
        return "flat (constant, or dominated by fixed overhead)"
    if exponent < 0.75:
        return "sub-linear"
    if exponent < 1.25:
        return "approximately linear (n log n is indistinguishable at this range)"
    if exponent < 1.75:
        return "between linear and quadratic"
    if exponent < 2.4:
        return "approximately quadratic"
    return "super-quadratic"


def growth_estimate(points: list[tuple[int, float]]) -> dict[str, Any] | None:
    """Fit ``time ~ c * n^k`` on points with reliable timings.

    Returns ``None`` when fewer than two usable points exist.
    """
    usable = [(n, t) for n, t in points if n > 0 and t >= MIN_RELIABLE_MS]
    if len(usable) < 2:
        return None
    xs = [math.log(n) for n, _ in usable]
    ys = [math.log(t) for _, t in usable]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys, strict=True))
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    caveats = []
    if len(usable) < 3:
        caveats.append("only two reliable points; the exponent is a rough indication")
    if r_squared < 0.9:
        caveats.append("poor fit (R^2 < 0.9); growth is not a clean power law over this range")
    if len(usable) < len(points):
        caveats.append(f"{len(points) - len(usable)} point(s) below {MIN_RELIABLE_MS} ms were excluded")
    return {
        "exponent": round(slope, 3),
        "r_squared": round(r_squared, 4),
        "label": growth_label(slope),
        "points_used": [n for n, _ in usable],
        "caveats": caveats,
    }
