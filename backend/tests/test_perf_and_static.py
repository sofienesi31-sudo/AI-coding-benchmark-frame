"""Performance statistics and static analysis (no sandbox needed)."""

from __future__ import annotations

import pytest

from aicb.analysis.static import analyze_source
from aicb.perf.stats import MIN_RELIABLE_MS, growth_estimate, growth_label, summarize

# ------------------------------------------------------------------- perf stats


def test_summarize_basic_statistics() -> None:
    s = summarize([1.0, 2.0, 3.0, 4.0, 100.0])
    assert s["repeats"] == 5
    assert s["median_ms"] == 3.0
    assert s["min_ms"] == 1.0 and s["max_ms"] == 100.0
    assert s["noisy"] is True, "an outlier this large must be flagged"
    assert summarize([])["repeats"] == 0


def test_stable_timings_are_not_noisy() -> None:
    s = summarize([10.0, 10.1, 9.9, 10.0, 10.05])
    assert s["noisy"] is False and s["cv"] < 0.05


def test_tiny_timings_flagged_below_resolution() -> None:
    assert summarize([MIN_RELIABLE_MS / 10] * 5)["below_resolution"] is True


@pytest.mark.parametrize(("k", "label_part"), [(1.0, "linear"), (2.0, "quadratic"), (0.0, "flat")])
def test_growth_recovers_exact_power_laws(k: float, label_part: str) -> None:
    points = [(n, 1.0 * (n / 100) ** k) for n in (100, 1_000, 10_000, 100_000)]
    g = growth_estimate(points)
    assert g is not None
    assert g["exponent"] == pytest.approx(k, abs=0.05)
    assert label_part in g["label"]
    assert g["r_squared"] == pytest.approx(1.0, abs=1e-6)


def test_growth_needs_two_reliable_points() -> None:
    assert growth_estimate([(100, 5.0)]) is None
    assert growth_estimate([(100, MIN_RELIABLE_MS / 2), (1000, 5.0)]) is None, "sub-resolution points are dropped"


def test_growth_with_two_points_carries_caveat() -> None:
    g = growth_estimate([(1000, 1.0), (10_000, 10.0)])
    assert g is not None and g["caveats"], "a two-point fit must say it is rough"


def test_growth_labels_are_monotonic() -> None:
    assert "constant" in growth_label(0.1)
    assert "linear" in growth_label(1.0)
    assert "quadratic" in growth_label(2.0)
    assert "super" in growth_label(3.0)


# --------------------------------------------------------------- static analysis

CLEAN = '''def add(a: int, b: int) -> int:
    """Return the sum."""
    return a + b
'''

RISKY = """import subprocess

def run(cmd):
    return eval(cmd)

def shell(cmd):
    return subprocess.call(cmd, shell=True)
"""

COMPLEX = "def f(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(15)) + "    return -1\n"

TYPE_ERROR = """def f(x: int) -> str:
    return x + 1
"""


def test_clean_code_has_no_errors() -> None:
    report = analyze_source(CLEAN)
    assert not [f for f in report.findings if f.severity == "error"]
    for tool in ("ruff", "mypy", "radon", "bandit"):
        assert report.tools[tool]["status"] == "ok", report.tools[tool]


def test_bandit_flags_eval_and_shell() -> None:
    report = analyze_source(RISKY, tools=["bandit"])
    rules = {f.rule for f in report.findings if f.tool == "bandit"}
    assert "B307" in rules or "B102" in rules, rules  # eval
    assert any(r.startswith("B60") for r in rules), rules  # subprocess with shell=True
    for f in report.findings:
        assert f.line is not None


def test_radon_flags_high_complexity() -> None:
    report = analyze_source(COMPLEX, tools=["radon"])
    assert report.metrics["cyclomatic"]["max"] >= 15
    assert 0 <= report.metrics["maintainability_index"] <= 100
    assert any(f.tool == "radon" for f in report.findings)


def test_mypy_reports_type_error_with_line() -> None:
    report = analyze_source(TYPE_ERROR, tools=["mypy"])
    errs = [f for f in report.findings if f.tool == "mypy"]
    assert errs and errs[0].line == 2


def test_syntax_error_is_reported_not_raised() -> None:
    report = analyze_source("def broken(:\n    pass\n", tools=["ruff"])
    assert any(f.severity == "error" for f in report.findings)


def test_static_findings_are_not_functional_failures() -> None:
    """Style findings carry tool/rule/severity/location only; they never mark tests failed."""
    report = analyze_source("import os\ndef f( x ):\n  return x\n", tools=["ruff"])
    assert report.findings
    assert {f.severity for f in report.findings} <= {"info", "warning", "error", "style"}
