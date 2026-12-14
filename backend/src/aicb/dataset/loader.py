"""Load authored task YAML files and compiled dataset JSON files."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from aicb.dataset.schema import CompiledDataset, TaskSpec


class DatasetError(ValueError):
    pass


class _TaskLoader(yaml.SafeLoader):
    """SafeLoader with YAML 1.2 float syntax.

    PyYAML implements YAML 1.1, where ``1e16`` or ``1.0e16`` (no exponent sign) is a
    *string*. In a dataset that silently turns a float test input into text, so
    floats are resolved the YAML 1.2 way here.
    """


_FLOAT_RE = re.compile(
    r"""^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?
    |[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)
    |\.[0-9_]+(?:[eE][-+]?[0-9]+)?
    |[-+]?\.(?:inf|Inf|INF)
    |\.(?:nan|NaN|NAN))$""",
    re.X,
)
_TaskLoader.yaml_implicit_resolvers = {
    key: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:float"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_TaskLoader.add_implicit_resolver("tag:yaml.org,2002:float", _FLOAT_RE, list("-+0123456789."))


def load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return yaml.load(handle, Loader=_TaskLoader)  # noqa: S506 - SafeLoader subclass


def load_task_specs(tasks_dir: Path) -> list[TaskSpec]:
    """Load and validate every ``*.yaml`` file under ``tasks_dir`` (sorted by task id)."""
    specs: list[TaskSpec] = []
    errors: list[str] = []
    for path in sorted(tasks_dir.glob("*.yaml")):
        raw: Any = load_yaml(path)
        items = raw.get("tasks", []) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            errors.append(f"{path.name}: expected a list of tasks")
            continue
        for index, item in enumerate(items):
            try:
                specs.append(TaskSpec.model_validate(item))
            except ValidationError as exc:
                ident = item.get("id", f"#{index}") if isinstance(item, dict) else f"#{index}"
                errors.append(f"{path.name} {ident}: {exc}")
    ids = [s.id for s in specs]
    slugs = [s.slug for s in specs]
    for label, values in (("task id", ids), ("slug", slugs)):
        dupes = sorted({v for v in values if values.count(v) > 1})
        if dupes:
            errors.append(f"duplicate {label}s: {dupes}")
    if errors:
        raise DatasetError("dataset validation failed:\n" + "\n".join(errors))
    return sorted(specs, key=lambda s: s.id)


def load_compiled(path: Path) -> CompiledDataset:
    with path.open(encoding="utf-8") as handle:
        return CompiledDataset.model_validate(json.load(handle))


def latest_compiled(compiled_dir: Path) -> Path | None:
    candidates = sorted(compiled_dir.glob("dataset-v*.json"))
    return candidates[-1] if candidates else None
