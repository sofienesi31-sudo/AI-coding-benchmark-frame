"""Compile authored task specs into an immutable, content-hashed dataset version.

Steps per task:

1. Expand generated-test specs into concrete inputs (seeded random / derandomized
   Hypothesis) and performance workloads (hash of each input recorded).
2. Run the reference implementation **through the configured executor** on every input.
3. Fail if the reference disagrees with any hand-authored expected value.
4. Fill expected values of generated inputs from the reference (``expected_source``
   is recorded per case so reports can distinguish the two).
"""

from __future__ import annotations

import platform
import random
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, Literal

from aicb import __version__
from aicb.dataset.generators import generate_args, hypothesis_examples
from aicb.dataset.schema import (
    CompiledDataset,
    CompiledPerformance,
    CompiledTask,
    CompiledTestCase,
    CompiledWorkload,
    TaskSpec,
    TestCaseSpec,
)
from aicb.engine.comparators import check_expected_error, compare
from aicb.sandbox.executors import ExecutionJob, Executor, HarnessTest
from aicb.serialization import canonical_json, decode, encode, sha256_of


class CompileError(RuntimeError):
    pass


def task_rng(task_id: str, *parts: object) -> random.Random:
    # String seeds are hashed with SHA-512 by random.Random: stable across platforms.
    return random.Random(":".join([task_id, *map(str, parts)]))


def perf_workload_args(task_id: str, perf: Any, size: int) -> list[Any]:
    rng = task_rng(task_id, "perf", perf.seed, size)
    return generate_args(args=perf.args, named_gen=perf.named, params=perf.params, rng=rng, n=size)


Visibility = Literal["public", "hidden"]


def _authored_cases(spec: TaskSpec) -> list[tuple[TestCaseSpec, Visibility, str]]:
    out: list[tuple[TestCaseSpec, Visibility, str]] = []
    groups: tuple[tuple[Visibility, list[Any], str], ...] = (
        ("public", spec.examples, "public"),
        ("hidden", spec.tests, "hidden"),
    )
    for visibility, items, prefix in groups:
        for i, case in enumerate(items, start=1):
            out.append((case, visibility, case.id or f"{prefix}-{i:02d}"))
    return out


def _generated_inputs(spec: TaskSpec) -> list[tuple[str, list[Any], Any]]:
    out: list[tuple[str, list[Any], Any]] = []
    for gi, gen in enumerate(spec.generated, start=1):
        if gen.strategy == "hypothesis":
            assert gen.args is not None
            examples = hypothesis_examples(gen.args, gen.count)
        else:
            rng = task_rng(spec.id, "gen", gi, gen.seed)
            seen: dict[str, list[Any]] = {}
            attempts = 0
            while len(seen) < gen.count and attempts < gen.count * 10:
                args = generate_args(args=gen.args, named_gen=gen.named, params=gen.params, rng=rng)
                seen.setdefault(canonical_json(encode(args)), args)
                attempts += 1
            examples = list(seen.values())
        for k, args in enumerate(examples, start=1):
            out.append((f"gen-{gen.strategy[:4]}-{gi}-{k:02d}", args, gen))
    return out


def compile_task(spec: TaskSpec, executor: Executor) -> CompiledTask:
    if not executor.executes_code:
        raise CompileError("compiling requires an executor that runs code (docker or unsafe-local)")
    timeout = spec.limits.timeout_s
    authored = _authored_cases(spec)
    generated = _generated_inputs(spec)

    tests = [
        HarnessTest(id=cid, args=encode(case.args), kwargs=encode(case.kwargs), timeout_s=case.timeout_s or timeout)
        for case, _, cid in authored
    ] + [HarnessTest(id=cid, args=encode(args), kwargs={}, timeout_s=timeout) for cid, args, _ in generated]

    result = executor.execute(
        ExecutionJob(
            candidate_code=spec.reference,
            invocation=spec.invocation.model_dump(),
            tests=tests,
            memory_mb=spec.limits.memory_mb or 256,
            collect_coverage=False,
        )
    )
    if result.status != "completed" or result.harness is None:
        raise CompileError(f"{spec.id}: reference run failed: {result.status} {result.detail}")
    if result.harness.get("import_error"):
        raise CompileError(f"{spec.id}: reference failed to import: {result.harness['import_error']}")
    outcomes = {t["id"]: t for t in result.harness["tests"]}

    problems: list[str] = []
    cases: list[CompiledTestCase] = []
    for case, visibility, cid in authored:
        outcome = outcomes[cid]
        if case.expect_error:
            if outcome["status"] != "error":
                problems.append(f"{cid}: reference did not raise {case.expect_error} (status {outcome['status']})")
            else:
                check = check_expected_error(outcome.get("error"), case.expect_error)
                if not check.equal:
                    problems.append(f"{cid}: {check.reason}")
        elif outcome["status"] != "ok":
            problems.append(f"{cid}: reference {outcome['status']}: {outcome.get('error', {}).get('message', '')}")
        else:
            check = compare(decode(outcome["value"]), decode(case.expected), spec.comparison)
            if not check.equal:
                problems.append(f"{cid}: reference disagrees with authored expectation: {check.reason}")
        cases.append(
            CompiledTestCase(
                id=cid,
                visibility=visibility,
                description=case.description,
                tags=case.tags or ["basic"],
                critical=case.critical,
                args=encode(case.args),
                kwargs=encode(case.kwargs),
                expected=None if case.expect_error else encode(decode(case.expected)),
                expect_error=case.expect_error,
                expected_source="authored",
                timeout_s=case.timeout_s or timeout,
            )
        )
    for cid, args, gen in generated:
        outcome = outcomes[cid]
        expect_error = None
        expected: Any = None
        if outcome["status"] == "ok":
            expected = outcome["value"]
        elif outcome["status"] == "error":
            expect_error = outcome["error"]["type"]
        else:
            problems.append(f"{cid}: reference {outcome['status']} on generated input")
            continue
        cases.append(
            CompiledTestCase(
                id=cid,
                visibility="hidden",
                description=gen.description,
                tags=gen.tags,
                critical=gen.critical,
                args=encode(args),
                kwargs={},
                expected=expected,
                expect_error=expect_error,
                expected_source="reference",
                timeout_s=timeout,
            )
        )
    if problems:
        raise CompileError(f"{spec.id} ({spec.title}):\n  " + "\n  ".join(problems))

    performance = None
    if spec.performance is not None:
        perf = spec.performance
        workloads = [
            CompiledWorkload(
                id=f"n={size}",
                size=size,
                seed=perf.seed,
                input_sha256=sha256_of(encode(perf_workload_args(spec.id, perf, size))),
            )
            for size in perf.sizes
        ]
        performance = CompiledPerformance(
            args=perf.args,
            named=perf.named,
            params=perf.params,
            seed=perf.seed,
            repeats=perf.repeats,
            timeout_s=perf.timeout_s,
            note=perf.note,
            workloads=workloads,
        )

    body: dict[str, Any] = {
        **spec.model_dump(exclude={"examples", "tests", "generated", "performance"}),
        "test_cases": [c.model_dump() for c in cases],
        "performance": performance.model_dump() if performance else None,
    }
    body["content_sha256"] = sha256_of(encode(body))
    return CompiledTask.model_validate(body)


def compile_dataset(
    specs: list[TaskSpec],
    executor: Executor,
    version: str,
    workers: int = 4,
    progress: Callable[[str], None] | None = None,
) -> CompiledDataset:
    errors: list[str] = []
    compiled: dict[str, CompiledTask] = {}

    def work(spec: TaskSpec) -> None:
        try:
            compiled[spec.id] = compile_task(spec, executor)
            if progress:
                progress(f"compiled {spec.id} ({len(compiled[spec.id].test_cases)} cases)")
        except CompileError as exc:
            errors.append(str(exc))
            if progress:
                progress(f"FAILED {spec.id}")

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        list(pool.map(work, specs))
    if errors:
        raise CompileError("dataset compilation failed:\n" + "\n".join(sorted(errors)))
    tasks = [compiled[s.id] for s in specs]
    return CompiledDataset(
        version=version,
        content_sha256=sha256_of([t.content_sha256 for t in tasks]),
        built_at=datetime.now(UTC).isoformat(timespec="seconds"),
        build_info={
            "aicb_version": __version__,
            "host_python": platform.python_version(),
            "executor": getattr(executor, "name", "unknown"),
            "task_count": len(tasks),
            "test_case_count": sum(len(t.test_cases) for t in tasks),
            "candidate_count": sum(len(t.candidates) for t in tasks),
        },
        tasks=tasks,
    )
