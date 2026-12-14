"""Output comparison, performed on the host after decoding sandbox results.

Rules shared by every mode:

* ``bool`` is never equal to ``int`` (``True`` vs ``1`` is a type error in an answer).
* ``int`` and ``float`` compare numerically (``2 == 2.0``) in ``exact`` mode.
* tuples and lists are interchangeable (YAML/JSON cannot express tuples).
* ``NaN`` equals ``NaN`` (an expected NaN is a deliberate answer).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aicb.dataset.schema import Comparison
from aicb.serialization import canonical_json, encode, sha256_of

FloatCmp = Callable[[float, float], bool]


@dataclass(frozen=True)
class CompareOutcome:
    equal: bool
    reason: str | None = None


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _numbers_equal(a: float, b: float, float_cmp: FloatCmp | None) -> bool:
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    if float_cmp is not None and (isinstance(a, float) or isinstance(b, float)):
        return float_cmp(float(a), float(b))
    return a == b


def first_difference(actual: Any, expected: Any, float_cmp: FloatCmp | None = None, path: str = "") -> str | None:
    """Return a description of the first difference, or ``None`` when equal."""
    where = path or "result"
    if isinstance(actual, bool) or isinstance(expected, bool):
        if type(actual) is type(expected) and actual == expected:
            return None
        return f"{where}: got {actual!r} ({type(actual).__name__}), expected {expected!r} ({type(expected).__name__})"
    if _is_number(actual) and _is_number(expected):
        return (
            None if _numbers_equal(actual, expected, float_cmp) else f"{where}: got {actual!r}, expected {expected!r}"
        )
    if isinstance(actual, (list, tuple)) and isinstance(expected, (list, tuple)):
        for i, (a, e) in enumerate(zip(actual, expected, strict=False)):
            diff = first_difference(a, e, float_cmp, f"{where}[{i}]")
            if diff:
                return diff
        if len(actual) != len(expected):
            return f"{where}: length {len(actual)}, expected length {len(expected)}"
        return None
    if isinstance(actual, dict) and isinstance(expected, dict):
        missing = [k for k in expected if k not in actual]
        extra = [k for k in actual if k not in expected]
        if missing:
            return f"{where}: missing key {missing[0]!r}"
        if extra:
            return f"{where}: unexpected key {extra[0]!r}"
        for key in expected:
            diff = first_difference(actual[key], expected[key], float_cmp, f"{where}[{key!r}]")
            if diff:
                return diff
        return None
    if isinstance(actual, (set, frozenset)) and isinstance(expected, (set, frozenset)):
        if actual == expected:
            return None
        missing = sorted(map(repr, expected - actual))[:3]
        extra = sorted(map(repr, actual - expected))[:3]
        return f"{where}: set differs (missing {missing}, extra {extra})"
    if type(actual) is not type(expected):
        got, want = type(actual).__name__, type(expected).__name__
        return f"{where}: got {got} {_short(actual)}, expected {want} {_short(expected)}"
    return None if actual == expected else f"{where}: got {_short(actual)}, expected {_short(expected)}"


def _short(value: Any, limit: int = 120) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _key(value: Any) -> str:
    return canonical_json(encode(_lists(value)))


def _lists(value: Any) -> Any:
    """Normalise tuples to lists recursively (for canonical keys)."""
    if isinstance(value, (list, tuple)):
        return [_lists(v) for v in value]
    if isinstance(value, dict):
        return {k: _lists(v) for k, v in value.items()}
    return value


def compare(actual: Any, expected: Any, comparison: Comparison) -> CompareOutcome:
    mode = comparison.mode
    float_cmp: FloatCmp | None = None
    if mode == "float":

        def float_cmp(a: float, b: float) -> bool:
            if math.isinf(a) or math.isinf(b):
                return a == b
            return math.isclose(a, b, rel_tol=comparison.rel_tol, abs_tol=comparison.abs_tol)

    if mode in ("exact", "float"):
        diff = first_difference(actual, expected, float_cmp)
        return CompareOutcome(diff is None, diff)

    if not isinstance(actual, (list, tuple, set, frozenset)):
        return CompareOutcome(False, f"expected a collection, got {type(actual).__name__}")
    expected_items = list(expected)
    actual_items = list(actual)

    if mode == "set":
        a_keys, e_keys = {_key(x) for x in actual_items}, {_key(x) for x in expected_items}
        if a_keys == e_keys:
            return CompareOutcome(True)
        return CompareOutcome(False, f"set differs: {len(e_keys - a_keys)} missing, {len(a_keys - e_keys)} unexpected")

    if mode == "unordered_nested":
        actual_items = [sorted(x, key=_key) if isinstance(x, (list, tuple)) else x for x in actual_items]
        expected_items = [sorted(x, key=_key) if isinstance(x, (list, tuple)) else x for x in expected_items]

    a_count, e_count = Counter(map(_key, actual_items)), Counter(map(_key, expected_items))
    if a_count == e_count:
        return CompareOutcome(True)
    missing = sum((e_count - a_count).values())
    extra = sum((a_count - e_count).values())
    return CompareOutcome(
        False,
        f"multiset differs: {missing} expected item(s) missing, {extra} unexpected item(s) "
        f"(got {len(actual_items)} items, expected {len(expected_items)})",
    )


def canonical_digest(value: Any, comparison: Comparison) -> str | None:
    """Order-insensitive digest of an output, used to verify performance-run outputs.

    Returns ``None`` for float comparisons: tolerance-based equality cannot be reduced
    to a hash without false mismatches, so those outputs are reported as unverified.
    """
    if comparison.mode == "float":
        return None
    value = _lists(value)
    if comparison.mode in ("unordered", "set", "unordered_nested") and isinstance(value, list):
        items = value
        if comparison.mode == "unordered_nested":
            items = [sorted(x, key=_key) if isinstance(x, list) else x for x in items]
        keys = sorted(_key(x) for x in items)
        if comparison.mode == "set":
            keys = sorted(set(keys))
        return sha256_of(keys)
    return sha256_of(encode(value))


def check_expected_error(error: dict[str, Any] | None, expected_name: str) -> CompareOutcome:
    if error is None:
        return CompareOutcome(False, f"expected {expected_name} to be raised, but the call returned")
    mro = error.get("mro") or [error.get("type")]
    if expected_name in mro:
        return CompareOutcome(True)
    return CompareOutcome(False, f"expected {expected_name}, got {error.get('type')}: {error.get('message', '')[:200]}")
