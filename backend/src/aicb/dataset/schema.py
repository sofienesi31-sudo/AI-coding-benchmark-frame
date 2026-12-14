"""Pydantic schemas for benchmark tasks (authored source) and the compiled dataset."""

from __future__ import annotations

import ast
import re
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TASK_ID_RE = re.compile(r"^TASK-\d{3}$")
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class Category(StrEnum):
    DATA_STRUCTURES = "data_structures"
    ALGORITHMS = "algorithms"
    PYTHON_FUNDAMENTALS = "python_fundamentals"
    DATA_PROCESSING = "data_processing"
    ADVANCED = "advanced"


SUBCATEGORIES: dict[Category, set[str]] = {
    Category.DATA_STRUCTURES: {
        "arrays",
        "strings",
        "dictionaries",
        "sets",
        "stacks",
        "queues",
        "linked_lists",
        "trees",
        "graphs",
    },
    Category.ALGORITHMS: {
        "sorting",
        "searching",
        "binary_search",
        "recursion",
        "dynamic_programming",
        "greedy",
        "graph_traversal",
    },
    Category.PYTHON_FUNDAMENTALS: {
        "functions",
        "iterators",
        "generators",
        "decorators",
        "exception_handling",
        "file_processing",
        "oop",
    },
    Category.DATA_PROCESSING: {
        "csv",
        "json",
        "transformation",
        "nested_data",
        "unicode",
    },
    Category.ADVANCED: {
        "optimization",
        "memory_efficiency",
        "complexity",
        "concurrency",
        "numerical",
    },
}


class Difficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class CandidateKind(StrEnum):
    CORRECT = "correct"
    INEFFICIENT = "inefficient"
    EDGE_CASE_BUG = "edge_case_bug"
    INCORRECT_ASSUMPTION = "incorrect_assumption"
    POOR_ERROR_HANDLING = "poor_error_handling"
    MAINTAINABILITY = "maintainability"


FLAWED_KINDS = {
    CandidateKind.EDGE_CASE_BUG,
    CandidateKind.INCORRECT_ASSUMPTION,
    CandidateKind.POOR_ERROR_HANDLING,
}

TEST_TAGS = {
    "basic",
    "boundary",
    "empty",
    "duplicates",
    "negative",
    "large",
    "invalid",
    "unicode",
    "random",
    "property",
    "regression",
    "single",
    "ordering",
    "precision",
    "stateful",
    "whitespace",
    "nested",
    "overflow",
    "cycle",
    "disconnected",
}

ARG_ADAPTERS = {"linked_list", "tree", "iter", "tuple", "set", "text_file", "tuples"}
RESULT_ADAPTERS = {"linked_list", "tree", "list", "sorted", "repr"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Invocation(Strict):
    """How the harness calls the candidate.

    * ``function``: ``entry_point(*args, **kwargs)``.
    * ``class_ops``: ``args == [constructor_args, [[method, [args...]], ...]]``; the
      result is the list of method return values, with raised exceptions recorded as
      ``{"__error__": "ExceptionName"}``.
    * ``custom``: ``driver_code`` defines ``drive(module, *args, **kwargs)``.
    """

    kind: Literal["function", "class_ops", "custom"] = "function"
    entry_point: str
    arg_adapters: list[str | None] = Field(default_factory=list)
    result_adapter: str | None = None
    driver_code: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Invocation:
        for adapter in self.arg_adapters:
            if adapter is not None and adapter not in ARG_ADAPTERS:
                raise ValueError(f"unknown arg adapter {adapter!r}")
        if self.result_adapter is not None and self.result_adapter not in RESULT_ADAPTERS:
            raise ValueError(f"unknown result adapter {self.result_adapter!r}")
        if self.kind == "custom":
            if not self.driver_code:
                raise ValueError("custom invocation requires driver_code")
            tree = ast.parse(self.driver_code)
            if not any(isinstance(n, ast.FunctionDef) and n.name == "drive" for n in tree.body):
                raise ValueError("driver_code must define drive(module, *args, **kwargs)")
        elif self.driver_code:
            raise ValueError("driver_code is only allowed for kind='custom'")
        return self


class Comparison(Strict):
    """How actual output is compared with expected output (on the host)."""

    mode: Literal["exact", "float", "unordered", "unordered_nested", "set"] = "exact"
    rel_tol: float = 1e-9
    abs_tol: float = 1e-9


class Limits(Strict):
    timeout_s: float = Field(default=2.0, gt=0, le=60)
    memory_mb: int | None = Field(default=None, ge=16, le=4096)


class TestCaseSpec(Strict):
    id: str | None = None
    description: str | None = None
    args: list[Any] = Field(default_factory=list)
    kwargs: dict[str, Any] = Field(default_factory=dict)
    expected: Any = None
    expect_error: str | None = None
    tags: list[str] = Field(default_factory=list)
    critical: bool = False
    timeout_s: float | None = Field(default=None, gt=0, le=60)

    @field_validator("tags")
    @classmethod
    def _tags(cls, tags: list[str]) -> list[str]:
        unknown = set(tags) - TEST_TAGS
        if unknown:
            raise ValueError(f"unknown test tags {sorted(unknown)}")
        return tags


class GeneratedSpec(Strict):
    """Inputs produced from the generator DSL; expected values come from the reference."""

    strategy: Literal["random", "hypothesis"] = "random"
    args: list[Any] | None = None
    named: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    count: int = Field(default=10, ge=1, le=200)
    seed: int = 0
    tags: list[str] = Field(default_factory=lambda: ["random"])
    critical: bool = False
    description: str | None = None

    @model_validator(mode="after")
    def _check(self) -> GeneratedSpec:
        if (self.args is None) == (self.named is None):
            raise ValueError("generated spec needs exactly one of 'args' or 'named'")
        if self.strategy == "hypothesis" and self.named is not None:
            raise ValueError("hypothesis strategy only supports DSL 'args'")
        return self


class PerformanceSpec(Strict):
    """Workload for performance benchmarking; ``$n`` in the DSL is replaced by the size."""

    args: list[Any] | None = None
    named: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    sizes: list[int] = Field(default_factory=lambda: [100, 1_000, 10_000, 100_000])
    repeats: int = Field(default=5, ge=1, le=50)
    timeout_s: float = Field(default=10.0, gt=0, le=300)
    seed: int = 1234
    note: str | None = None

    @model_validator(mode="after")
    def _check(self) -> PerformanceSpec:
        if (self.args is None) == (self.named is None):
            raise ValueError("performance spec needs exactly one of 'args' or 'named'")
        if self.sizes != sorted(set(self.sizes)) or not self.sizes:
            raise ValueError("sizes must be non-empty, unique and ascending")
        return self


class FailurePattern(Strict):
    id: str
    description: str


class CandidateSpec(Strict):
    key: str
    title: str
    kind: CandidateKind
    origin: str = "synthetic"
    rationale: str = Field(min_length=10, description="Why this candidate is in the benchmark.")
    expected_outcome: str = Field(min_length=5)
    code: str

    @field_validator("key")
    @classmethod
    def _key(cls, key: str) -> str:
        if not KEY_RE.match(key):
            raise ValueError(f"invalid candidate key {key!r}")
        return key


class TaskSpec(Strict):
    id: str
    slug: str
    title: str
    category: Category
    subcategory: str
    difficulty: Difficulty
    description: str
    input_spec: str
    output_spec: str
    constraints: list[str]
    expected_behavior: str
    known_failure_patterns: list[FailurePattern] = Field(min_length=1)
    invocation: Invocation
    comparison: Comparison = Field(default_factory=Comparison)
    limits: Limits = Field(default_factory=Limits)
    examples: list[TestCaseSpec] = Field(min_length=1)
    tests: list[TestCaseSpec] = Field(min_length=3)
    generated: list[GeneratedSpec] = Field(default_factory=list)
    performance: PerformanceSpec | None = None
    reference: str
    candidates: list[CandidateSpec] = Field(min_length=2)
    synthetic: bool = True

    @model_validator(mode="after")
    def _check(self) -> TaskSpec:
        if not TASK_ID_RE.match(self.id):
            raise ValueError(f"invalid task id {self.id!r}")
        if not KEY_RE.match(self.slug):
            raise ValueError(f"invalid slug {self.slug!r}")
        if self.subcategory not in SUBCATEGORIES[self.category]:
            raise ValueError(f"subcategory {self.subcategory!r} not valid for {self.category}")
        keys = [c.key for c in self.candidates]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate candidate keys")
        ids = [t.id for t in [*self.examples, *self.tests] if t.id]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate test ids")
        for code_label, code in [("reference", self.reference)] + [
            (f"candidate {c.key}", c.code) for c in self.candidates
        ]:
            try:
                ast.parse(code)
            except SyntaxError as exc:  # pragma: no cover - surfaced as validation error
                raise ValueError(f"{code_label} has a syntax error: {exc}") from exc
        if not defines_name(self.reference, self.invocation.entry_point):
            raise ValueError(f"reference does not define {self.invocation.entry_point!r}")
        return self


def defines_name(code: str, name: str) -> bool:
    """True if ``name`` is bound at module top level (def, class or assignment)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return True
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return True
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if (alias.asname or alias.name) == name:
                    return True
    return False


# --------------------------------------------------------------------------------------
# Compiled dataset
# --------------------------------------------------------------------------------------


class CompiledTestCase(Strict):
    id: str
    visibility: Literal["public", "hidden"]
    description: str | None = None
    tags: list[str]
    critical: bool
    args: Any  # encoded (see aicb.serialization)
    kwargs: Any
    expected: Any = None  # encoded; None when expect_error is set
    expect_error: str | None = None
    expected_source: Literal["authored", "reference"]
    timeout_s: float


class CompiledWorkload(Strict):
    id: str
    size: int
    seed: int
    input_sha256: str


class CompiledPerformance(Strict):
    args: list[Any] | None = None
    named: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    seed: int
    repeats: int
    timeout_s: float
    note: str | None = None
    workloads: list[CompiledWorkload]


class CompiledTask(Strict):
    id: str
    slug: str
    title: str
    category: Category
    subcategory: str
    difficulty: Difficulty
    description: str
    input_spec: str
    output_spec: str
    constraints: list[str]
    expected_behavior: str
    known_failure_patterns: list[FailurePattern]
    invocation: Invocation
    comparison: Comparison
    limits: Limits
    reference: str
    candidates: list[CandidateSpec]
    test_cases: list[CompiledTestCase]
    performance: CompiledPerformance | None = None
    synthetic: bool = True
    content_sha256: str


class CompiledDataset(Strict):
    name: str = "aicb-core"
    version: str
    content_sha256: str
    built_at: str
    build_info: dict[str, Any]
    tasks: list[CompiledTask]
