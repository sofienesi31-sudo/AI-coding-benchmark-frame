"""Shared fixtures.

Tests that need the Docker sandbox are marked ``docker`` and skip (with the reason)
when the daemon or the sandbox image is unavailable. CI builds the image first, so
they run there.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aicb.config import REPO_ROOT
from aicb.dataset.loader import latest_compiled, load_compiled, load_task_specs
from aicb.dataset.schema import CompiledDataset, CompiledTask, TaskSpec
from aicb.engine.evaluator import CandidateEvaluation, TestResult
from aicb.sandbox.executors import DockerExecutor, ExecutionJob, HarnessTest

DATASET_DIR = REPO_ROOT / "dataset"


@pytest.fixture(scope="session")
def task_specs() -> list[TaskSpec]:
    return load_task_specs(DATASET_DIR / "tasks")


@pytest.fixture(scope="session")
def compiled_path() -> Path:
    path = latest_compiled(DATASET_DIR / "compiled")
    assert path is not None, "no compiled dataset; run `aicb dataset build`"
    return path


@pytest.fixture(scope="session")
def compiled(compiled_path: Path) -> CompiledDataset:
    return load_compiled(compiled_path)


@pytest.fixture(scope="session")
def tasks_by_id(compiled: CompiledDataset) -> dict[str, CompiledTask]:
    return {t.id: t for t in compiled.tasks}


@pytest.fixture(scope="session")
def docker_executor() -> DockerExecutor:
    executor = DockerExecutor()
    ok, detail = executor.availability()
    if not ok:
        pytest.skip(f"docker sandbox unavailable: {detail}")
    return executor


def make_job(code: str, tests: list[tuple[str, list[Any]]], entry: str = "f", timeout_s: float = 2.0) -> ExecutionJob:
    return ExecutionJob(
        candidate_code=code,
        invocation={"kind": "function", "entry_point": entry, "arg_adapters": [], "result_adapter": None},
        tests=[HarnessTest(id=tid, args=args, timeout_s=timeout_s) for tid, args in tests],
    )


def make_test(test_id: str, status: str = "passed", critical: bool = False, visibility: str = "public") -> TestResult:
    return TestResult(
        test_id=test_id,
        visibility=visibility,  # type: ignore[arg-type]
        tags=["basic"],
        critical=critical,
        status=status,  # type: ignore[arg-type]
        expected_source="authored",
        input_display="[]",
    )


def make_eval(key: str, tests: list[TestResult], status: str = "completed", **extra: Any) -> CandidateEvaluation:
    counts = {
        "passed": sum(t.status == "passed" for t in tests),
        "total": len(tests),
        "critical_failed": sum(t.critical and t.status != "passed" for t in tests),
    }
    return CandidateEvaluation(
        task_id="TASK-000",
        candidate_key=key,
        code_sha256="0" * 64,
        status=status,  # type: ignore[arg-type]
        structure={"syntax_ok": True, "entry_point_found": True},
        tests=tests,
        counts=counts,
        **extra,
    )
