"""Evaluate candidate solutions for a compiled task.

Order of work for one task:

1. The **reference** implementation is evaluated first in the same run, under the same
   limits, to provide the performance baseline and the output digests used to verify
   performance-run outputs.
2. Each candidate: structure check -> static analysis (host, parse-only) -> sandbox
   execution -> host-side comparison -> coverage -> performance statistics.

All results are plain data (pydantic models). Scoring lives in :mod:`aicb.scoring`.
"""

from __future__ import annotations

import ast
import hashlib
from collections import Counter
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from aicb.analysis.static import StaticReport, analyze_source
from aicb.dataset.compiler import perf_workload_args
from aicb.dataset.schema import CompiledTask, CompiledTestCase, defines_name
from aicb.engine.comparators import canonical_digest, check_expected_error, compare
from aicb.perf.stats import growth_estimate, summarize
from aicb.sandbox.executors import ExecutionJob, Executor, HarnessTest, HarnessWorkload
from aicb.serialization import decode, encode, sha256_of, to_display

REFERENCE_KEY = "__reference__"

TestStatus = Literal[
    "passed",
    "failed",
    "error",
    "timeout",
    "memory_error",
    "crashed",
    "wrong_exception",
    "missing_exception",
    "skipped",
]

BASE_LIMITATIONS = [
    "Passing every test is evidence of correctness on the tested inputs only; "
    "it does not prove the solution is correct.",
    "Expected values of generated tests come from the reference implementation (differential testing); "
    "a bug shared with the reference would go undetected.",
    "Per-test durations include tracemalloc overhead and are not used for performance scoring.",
]


class TestResult(BaseModel):
    test_id: str
    visibility: Literal["public", "hidden"]
    tags: list[str]
    critical: bool
    status: TestStatus
    expected_source: str
    input_display: str
    expected_display: str | None = None
    actual_display: str | None = None
    reason: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    error_line: int | None = None
    traceback: str | None = None
    duration_ms: float | None = None
    peak_memory_bytes: int | None = None
    stdout: str | None = None


class PerfPoint(BaseModel):
    workload_id: str
    size: int
    status: str
    stats: dict[str, Any] = Field(default_factory=dict)
    timings_ms: list[float] = Field(default_factory=list)
    peak_memory_bytes: int | None = None
    output_digest: str | None = None
    output_verified: bool | None = None
    verification_note: str | None = None
    error: str | None = None


class PerformanceReport(BaseModel):
    points: list[PerfPoint] = Field(default_factory=list)
    growth: dict[str, Any] | None = None
    memory_growth: dict[str, Any] | None = None
    note: str | None = None


class CandidateEvaluation(BaseModel):
    task_id: str
    candidate_key: str
    code_sha256: str
    status: Literal["completed", "skipped", "structure_error", "sandbox_error", "timeout"]
    detail: str | None = None
    structure: dict[str, Any]
    tests: list[TestResult] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    coverage: dict[str, Any] | None = None
    performance: PerformanceReport | None = None
    static: StaticReport = Field(default_factory=StaticReport)
    execution: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)


class WorkloadCache:
    """Generated performance inputs, shared by all candidates of a run."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, int], list[Any]] = {}

    def get(self, task: CompiledTask, size: int) -> list[Any]:
        key = (task.id, size)
        if key not in self._cache:
            assert task.performance is not None
            args = perf_workload_args(task.id, task.performance, size)
            workload = next(w for w in task.performance.workloads if w.size == size)
            if sha256_of(encode(args)) != workload.input_sha256:
                raise RuntimeError(
                    f"{task.id} n={size}: regenerated workload does not match the dataset version "
                    "(generator drift); rebuild the dataset or pin the generator version"
                )
            self._cache[key] = args
        return self._cache[key]


def structure_check(task: CompiledTask, code: str) -> dict[str, Any]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return {
            "syntax_ok": False,
            "entry_point_found": False,
            "syntax_error": {"message": exc.msg, "line": exc.lineno, "column": exc.offset},
        }
    entry = task.invocation.entry_point
    found = task.invocation.kind == "custom" or defines_name(code, entry)
    found_imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found_imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found_imports.add(node.module or "")
    imports = sorted(found_imports)
    return {
        "syntax_ok": True,
        "entry_point_found": found,
        "entry_point": entry,
        "imports": imports,
        "lines": len(code.splitlines()),
    }


def _judge(case: CompiledTestCase, raw: dict[str, Any], task: CompiledTask) -> TestResult:
    status = raw.get("status")
    error = raw.get("error") or {}
    base: dict[str, Any] = {
        "test_id": case.id,
        "visibility": case.visibility,
        "tags": case.tags,
        "critical": case.critical,
        "expected_source": case.expected_source,
        "input_display": to_display(case.args, 600),
        "expected_display": f"raises {case.expect_error}" if case.expect_error else to_display(case.expected, 600),
        "duration_ms": raw.get("duration_ms"),
        "peak_memory_bytes": raw.get("peak_memory_bytes"),
        "stdout": raw.get("stdout") or None,
    }
    if error:
        loc = error.get("location") or {}
        base.update(
            error_type=error.get("type"),
            error_message=(error.get("message") or "")[:500],
            error_line=loc.get("line"),
            traceback=error.get("traceback"),
        )

    if status in ("timeout", "memory_error", "crashed"):
        reason = {
            "timeout": f"exceeded the {case.timeout_s}s per-test limit",
            "memory_error": "ran out of memory under the per-test limit",
            "crashed": f"test process died ({raw.get('signal') or raw.get('reason') or 'unknown'})",
        }[status]
        return TestResult(status=status, reason=reason, **base)
    if status == "harness_error":
        return TestResult(status="crashed", reason=f"harness error: {error.get('message', '')}", **base)

    if case.expect_error:
        if status == "ok":
            return TestResult(
                status="missing_exception",
                actual_display=to_display(raw.get("value"), 600),
                reason=f"expected {case.expect_error} to be raised, but a value was returned",
                **base,
            )
        check = check_expected_error(error, case.expect_error)
        return TestResult(status="passed" if check.equal else "wrong_exception", reason=check.reason, **base)

    if status == "error":
        return TestResult(
            status="error", reason=f"raised {error.get('type')}: {error.get('message', '')[:200]}", **base
        )
    actual = decode(raw.get("value"))
    check = compare(actual, decode(case.expected), task.comparison)
    return TestResult(
        status="passed" if check.equal else "failed",
        reason=check.reason,
        actual_display=to_display(raw.get("value"), 600),
        **base,
    )


def _perf_points(task: CompiledTask, raw_perf: list[dict[str, Any]], sizes: dict[str, int]) -> PerformanceReport:
    points = []
    for raw in raw_perf:
        point = PerfPoint(workload_id=raw["id"], size=sizes[raw["id"]], status=raw.get("status", "unknown"))
        if point.status == "ok":
            point.timings_ms = [round(t, 6) for t in raw.get("timings_ms", [])]
            point.stats = summarize(point.timings_ms)
            point.peak_memory_bytes = raw.get("peak_memory_bytes")
            point.output_digest = canonical_digest(decode(raw.get("value")), task.comparison)
        elif point.status == "skipped":
            point.error = raw.get("reason")
        elif point.status == "timeout":
            point.error = f"exceeded {task.performance.timeout_s if task.performance else '?'}s for all repeats"
        else:
            err = raw.get("error") or {}
            point.error = f"{err.get('type', point.status)}: {err.get('message', raw.get('reason', ''))}"[:300]
        points.append(point)
    ok = [(p.size, p.stats["median_ms"]) for p in points if p.status == "ok"]
    mem = [(p.size, float(p.peak_memory_bytes or 0) / 1000.0) for p in points if p.status == "ok"]
    growth = growth_estimate(ok)
    memory_growth = growth_estimate([(n, m) for n, m in mem if m > 0])
    return PerformanceReport(
        points=points,
        growth=growth,
        memory_growth=memory_growth,
        note=task.performance.note if task.performance else None,
    )


def evaluate_candidate(
    task: CompiledTask,
    code: str,
    candidate_key: str,
    executor: Executor,
    *,
    run_static: bool = True,
    run_perf: bool = True,
    static_tools: list[str] | None = None,
    workload_cache: WorkloadCache | None = None,
    perf_sizes: list[int] | None = None,
) -> CandidateEvaluation:
    code_sha = hashlib.sha256(code.encode("utf-8")).hexdigest()
    structure = structure_check(task, code)
    static = analyze_source(code, static_tools) if run_static else StaticReport()
    limitations = list(BASE_LIMITATIONS)
    evaluation = CandidateEvaluation(
        task_id=task.id,
        candidate_key=candidate_key,
        code_sha256=code_sha,
        status="completed",
        structure=structure,
        static=static,
        limitations=limitations,
    )
    if not structure["syntax_ok"] or not structure["entry_point_found"]:
        evaluation.status = "structure_error"
        evaluation.detail = (
            f"syntax error: {structure['syntax_error']['message']} (line {structure['syntax_error']['line']})"
            if not structure["syntax_ok"]
            else f"entry point {task.invocation.entry_point!r} is not defined at module level"
        )
        evaluation.tests = [
            TestResult(
                test_id=c.id,
                visibility=c.visibility,
                tags=c.tags,
                critical=c.critical,
                status="error",
                expected_source=c.expected_source,
                input_display=to_display(c.args, 600),
                reason=evaluation.detail,
            )
            for c in task.test_cases
        ]
        evaluation.counts = _counts(evaluation.tests)
        return evaluation

    tests = [HarnessTest(id=c.id, args=c.args, kwargs=c.kwargs, timeout_s=c.timeout_s) for c in task.test_cases]
    workloads: list[HarnessWorkload] = []
    sizes: dict[str, int] = {}
    if run_perf and task.performance is not None:
        cache = workload_cache or WorkloadCache()
        for w in task.performance.workloads:
            if perf_sizes and w.size not in perf_sizes:
                continue
            workloads.append(
                HarnessWorkload(
                    id=w.id,
                    args=encode(cache.get(task, w.size)),
                    repeats=task.performance.repeats,
                    timeout_s=task.performance.timeout_s,
                )
            )
            sizes[w.id] = w.size

    result = executor.execute(
        ExecutionJob(
            candidate_code=code,
            invocation=task.invocation.model_dump(),
            tests=tests,
            perf=workloads,
            memory_mb=task.limits.memory_mb or 256,
        )
    )
    evaluation.execution = {
        "executor": result.executor,
        "status": result.status,
        "detail": result.detail,
        "wall_time_ms": round(result.wall_time_ms, 1),
        "environment": result.environment,
        "exit_code": result.exit_code,
    }
    if result.status != "completed" or result.harness is None:
        evaluation.status = result.status if result.status in ("skipped", "timeout") else "sandbox_error"
        evaluation.detail = result.detail
        status: TestStatus = "skipped" if result.status == "skipped" else "error"
        evaluation.tests = [
            TestResult(
                test_id=c.id,
                visibility=c.visibility,
                tags=c.tags,
                critical=c.critical,
                status=status,
                expected_source=c.expected_source,
                input_display=to_display(c.args, 600),
                reason=result.detail,
            )
            for c in task.test_cases
        ]
        evaluation.counts = _counts(evaluation.tests)
        if result.status == "skipped":
            limitations.append(
                "Execution was skipped (safe mode): no functional or performance evidence exists for this candidate."
            )
        return evaluation

    harness = result.harness
    evaluation.execution["harness_python"] = harness.get("python_version")
    evaluation.execution["per_test_isolation"] = harness.get("per_test_isolation")
    if harness.get("import_error"):
        err = harness["import_error"]
        detail = f"candidate failed at {err.get('phase')}: {err.get('type')}: {err.get('message')}"
        evaluation.detail = detail
        evaluation.tests = [
            TestResult(
                test_id=c.id,
                visibility=c.visibility,
                tags=c.tags,
                critical=c.critical,
                status="error",
                expected_source=c.expected_source,
                input_display=to_display(c.args, 600),
                reason=detail,
                error_type=err.get("type"),
                error_message=err.get("message"),
            )
            for c in task.test_cases
        ]
        evaluation.counts = _counts(evaluation.tests)
        return evaluation

    raw_tests = {t["id"]: t for t in harness.get("tests", [])}
    evaluation.tests = [
        _judge(c, raw_tests.get(c.id, {"status": "crashed", "reason": "no result returned"}), task)
        for c in task.test_cases
    ]
    evaluation.counts = _counts(evaluation.tests)

    cov = harness.get("coverage")
    if cov and cov.get("executable_lines"):
        executable, executed = set(cov["executable_lines"]), set(cov["executed_lines"])
        evaluation.coverage = {
            "executable_lines": len(executable),
            "executed_lines": len(executed),
            "ratio": round(len(executed) / len(executable), 4),
            "missed_lines": sorted(executable - executed),
            "method": "sys.monitoring LINE events over the whole test suite",
        }
    if workloads:
        evaluation.performance = _perf_points(task, harness.get("perf", []), sizes)
        limitations.append(
            "Timings were measured inside a container sharing the host CPU; absolute values depend on the "
            "machine and its load. Compare candidates only within the same run."
        )
    return evaluation


def _counts(tests: list[TestResult]) -> dict[str, int]:
    counter = Counter(t.status for t in tests)
    counts = {
        status: counter.get(status, 0)
        for status in (
            "passed",
            "failed",
            "error",
            "timeout",
            "memory_error",
            "crashed",
            "wrong_exception",
            "missing_exception",
            "skipped",
        )
    }
    counts["total"] = len(tests)
    counts["critical_failed"] = sum(1 for t in tests if t.critical and t.status != "passed")
    counts["public_passed"] = sum(1 for t in tests if t.visibility == "public" and t.status == "passed")
    counts["public_total"] = sum(1 for t in tests if t.visibility == "public")
    counts["hidden_passed"] = sum(1 for t in tests if t.visibility == "hidden" and t.status == "passed")
    counts["hidden_total"] = sum(1 for t in tests if t.visibility == "hidden")
    return counts


def verify_against_reference(reference: CandidateEvaluation, candidate: CandidateEvaluation) -> None:
    """Mark each performance output as verified (or not) against the reference digest."""
    if not reference.performance or not candidate.performance:
        return
    ref = {p.workload_id: p for p in reference.performance.points}
    for point in candidate.performance.points:
        ref_point = ref.get(point.workload_id)
        if point.status != "ok":
            continue
        if ref_point is None or ref_point.status != "ok":
            point.verification_note = "reference did not complete this workload; output not verified"
        elif point.output_digest is None or ref_point.output_digest is None:
            point.verification_note = "float comparison: outputs cannot be verified by digest"
        else:
            point.output_verified = point.output_digest == ref_point.output_digest
            if not point.output_verified:
                point.verification_note = "output differs from the reference on this workload"


def evaluate_task(
    task: CompiledTask,
    candidates: list[tuple[str, str]],
    executor: Executor,
    *,
    run_static: bool = True,
    run_perf: bool = True,
    static_tools: list[str] | None = None,
    perf_sizes: list[int] | None = None,
    progress: Callable[[str], None] | None = None,
) -> tuple[CandidateEvaluation | None, list[CandidateEvaluation]]:
    """Evaluate the reference baseline and every ``(key, code)`` candidate."""
    cache = WorkloadCache()
    reference = None
    if run_perf and task.performance is not None and executor.executes_code:
        reference = evaluate_candidate(
            task,
            task.reference,
            REFERENCE_KEY,
            executor,
            run_static=False,
            run_perf=True,
            workload_cache=cache,
            perf_sizes=perf_sizes,
        )
    results = []
    for key, code in candidates:
        if progress:
            progress(f"{task.id}/{key}")
        evaluation = evaluate_candidate(
            task,
            code,
            key,
            executor,
            run_static=run_static,
            run_perf=run_perf,
            static_tools=static_tools,
            workload_cache=cache,
            perf_sizes=perf_sizes,
        )
        if reference is not None:
            verify_against_reference(reference, evaluation)
        results.append(evaluation)
    return reference, results
