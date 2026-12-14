"""Dataset integrity: authored YAML, generators and the compiled artifact."""

from __future__ import annotations

import random
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from aicb.dataset.compiler import perf_workload_args, task_rng
from aicb.dataset.generators import NAMED, GeneratorError, gen_value, hypothesis_examples, resolve_bound
from aicb.dataset.loader import load_yaml
from aicb.dataset.schema import FLAWED_KINDS, CandidateKind, Category, CompiledDataset, TaskSpec, defines_name
from aicb.serialization import encode, sha256_of

# ------------------------------------------------------------------ authored specs


def test_at_least_100_tasks_across_all_categories(task_specs: list[TaskSpec]) -> None:
    assert len(task_specs) >= 100
    by_cat = Counter(s.category for s in task_specs)
    assert set(by_cat) == set(Category), by_cat
    assert min(by_cat.values()) >= 10


def test_ids_and_slugs_are_unique(task_specs: list[TaskSpec]) -> None:
    ids = [s.id for s in task_specs]
    slugs = [s.slug for s in task_specs]
    assert len(ids) == len(set(ids))
    assert len(slugs) == len(set(slugs))


def test_every_task_has_a_correct_and_a_flawed_candidate(task_specs: list[TaskSpec]) -> None:
    for s in task_specs:
        kinds = {c.kind for c in s.candidates}
        assert CandidateKind.CORRECT in kinds, s.id
        assert kinds & (FLAWED_KINDS | {CandidateKind.INEFFICIENT}), s.id


def test_all_candidate_kinds_are_represented(task_specs: list[TaskSpec]) -> None:
    kinds = Counter(c.kind for s in task_specs for c in s.candidates)
    assert set(kinds) == set(CandidateKind), kinds


def test_candidates_define_entry_point_and_are_documented(task_specs: list[TaskSpec]) -> None:
    for s in task_specs:
        if s.invocation.kind == "custom":
            continue
        for c in s.candidates:
            assert defines_name(c.code, s.invocation.entry_point), f"{s.id}/{c.key}"
            assert c.origin == "synthetic"
            assert len(c.rationale) >= 10


def test_known_failure_patterns_documented(task_specs: list[TaskSpec]) -> None:
    for s in task_specs:
        assert s.known_failure_patterns, s.id


def test_task_spec_rejects_bad_id(task_specs: list[TaskSpec]) -> None:
    data = task_specs[0].model_dump()
    data["id"] = "TASK-1"
    with pytest.raises(ValidationError):
        TaskSpec.model_validate(data)


def test_yaml_loader_uses_yaml_12_floats(tmp_path: Path) -> None:
    path = tmp_path / "f.yaml"
    path.write_text('[1e16, 1.0e16, -1.5e-3, 1.5, 3, "1e5", .inf, 2.]\n', encoding="utf-8")
    loaded = load_yaml(path)
    assert loaded[:5] == [1e16, 1e16, -1.5e-3, 1.5, 3]
    assert isinstance(loaded[0], float) and isinstance(loaded[4], int)
    assert loaded[5] == "1e5"
    assert loaded[6] == float("inf") and loaded[7] == 2.0


def test_defines_name() -> None:
    assert defines_name("def f(x):\n    return x\n", "f")
    assert defines_name("class F:\n    pass\n", "F")
    assert not defines_name("def g():\n    pass\n", "f")


# ------------------------------------------------------------------ generators


def test_generators_are_deterministic() -> None:
    spec = {"list": {"of": {"int": [-5, 5]}, "len": [0, 20]}}
    a = [gen_value(spec, random.Random(7)) for _ in range(3)]
    b = [gen_value(spec, random.Random(7)) for _ in range(3)]
    assert a == b
    assert all(isinstance(x, list) and all(-5 <= v <= 5 for v in x) for x in a)


def test_task_rng_depends_on_task_and_parts() -> None:
    assert task_rng("TASK-001", 1).random() == task_rng("TASK-001", 1).random()
    assert task_rng("TASK-001", 1).random() != task_rng("TASK-002", 1).random()


def test_unique_sorted_lists() -> None:
    out = gen_value(
        {"list": {"of": {"int": [0, 1000]}, "len": [50, 50], "unique": True, "sorted": True}}, random.Random(3)
    )
    assert out == sorted(set(out)) and len(out) == 50


def test_invalid_dsl_node_rejected() -> None:
    with pytest.raises(GeneratorError):
        gen_value({"int": [0, 1], "list": {}}, random.Random(0))


def test_size_placeholders() -> None:
    assert resolve_bound("$n", 100) == 100
    assert resolve_bound("-$n", 100) == -100
    assert resolve_bound("$n*3", 10) == 30
    assert resolve_bound("$n/2", 10) == 5
    assert resolve_bound(7, None) == 7


def test_hypothesis_examples_are_reproducible() -> None:
    specs = [{"list": {"of": {"int": [0, 9]}, "len": [0, 8]}}]
    assert hypothesis_examples(specs, 5) == hypothesis_examples(specs, 5)


@pytest.mark.parametrize("name", sorted(NAMED))
def test_named_generators_produce_argument_lists(name: str) -> None:
    gen = NAMED[name]
    args = gen(random.Random(1), **({"n": 50} if name.startswith("perf") else {}))
    assert isinstance(args, list)
    assert args == gen(random.Random(1), **({"n": 50} if name.startswith("perf") else {}))


# ------------------------------------------------------------------ compiled dataset


def test_compiled_dataset_matches_sources(compiled: CompiledDataset, task_specs: list[TaskSpec]) -> None:
    assert [t.id for t in compiled.tasks] == [s.id for s in task_specs]
    specs = {s.id: s for s in task_specs}
    for t in compiled.tasks:
        s = specs[t.id]
        assert t.reference == s.reference, f"{t.id}: compiled reference is stale; rebuild the dataset"
        assert [c.code for c in t.candidates] == [c.code for c in s.candidates], f"{t.id}: stale candidates"


def test_compiled_content_hash(compiled: CompiledDataset) -> None:
    assert compiled.content_sha256 == sha256_of([t.content_sha256 for t in compiled.tasks])
    for t in compiled.tasks[:20]:
        body = t.model_dump(exclude={"content_sha256"})
        assert sha256_of(encode(body)) == t.content_sha256, t.id


def test_compiled_tests_are_complete(compiled: CompiledDataset) -> None:
    total = 0
    for t in compiled.tasks:
        public = [c for c in t.test_cases if c.visibility == "public"]
        hidden = [c for c in t.test_cases if c.visibility == "hidden"]
        assert public and hidden, t.id
        assert len({c.id for c in t.test_cases}) == len(t.test_cases), f"{t.id}: duplicate case ids"
        for c in t.test_cases:
            if c.expect_error is not None:  # None is also a legitimate expected return value
                assert c.expected is None, f"{t.id}/{c.id}"
            assert c.timeout_s > 0
        total += len(t.test_cases)
    assert total >= 1000


def test_edge_case_categories_are_covered(compiled: CompiledDataset) -> None:
    tags = Counter(tag for t in compiled.tasks for c in t.test_cases for tag in c.tags)
    required_tags = ("empty", "boundary", "duplicates", "negative", "large", "invalid", "unicode", "random", "property")
    for required in (*required_tags, "regression"):
        assert tags[required] > 0, f"no tests tagged {required!r}"
    assert sum(1 for t in compiled.tasks for c in t.test_cases if c.expect_error) > 0, "no invalid-input error tests"


def test_perf_workloads_are_reproducible(compiled: CompiledDataset) -> None:
    perf_tasks = [t for t in compiled.tasks if t.performance]
    assert len(perf_tasks) >= 30
    for t in perf_tasks[:10]:
        assert t.performance is not None
        sizes = [w.size for w in t.performance.workloads]
        assert sizes == sorted(sizes) and len(sizes) >= 3, t.id
        w = t.performance.workloads[0]
        args = perf_workload_args(t.id, t.performance, w.size)
        assert sha256_of(encode(args)) == w.input_sha256, f"{t.id}: perf input not reproducible"
