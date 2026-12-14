from __future__ import annotations

import math

from aicb.dataset.schema import Comparison
from aicb.engine.comparators import canonical_digest, check_expected_error, compare, first_difference

EXACT = Comparison()


def test_exact_equal_and_type_sensitive() -> None:
    assert compare([1, 2], [1, 2], EXACT).equal
    assert not compare([1, 2], [2, 1], EXACT).equal
    assert compare((1, 2), [1, 2], EXACT).equal, "documented rule: tuples and lists are interchangeable"
    assert compare(2, 2.0, EXACT).equal, "documented rule: int and float compare numerically"
    assert not compare(1, True, EXACT).equal, "bool must not equal int"
    assert not compare([True], [1], EXACT).equal


def test_exact_reports_location_of_difference() -> None:
    out = compare({"a": [1, 2, 3]}, {"a": [1, 2, 4]}, EXACT)
    assert not out.equal and out.reason and "[2]" in out.reason


def test_float_tolerance() -> None:
    cmp = Comparison(mode="float", rel_tol=1e-6, abs_tol=1e-9)
    assert compare(0.1 + 0.2, 0.3, cmp).equal
    assert not compare(0.31, 0.3, cmp).equal
    assert compare([1.0000001, 2.0], [1.0, 2.0], cmp).equal
    assert compare(math.inf, math.inf, cmp).equal
    assert not compare(math.inf, 1e308, cmp).equal


def test_exact_mode_rejects_float_noise() -> None:
    assert not compare(0.1 + 0.2, 0.3, EXACT).equal


def test_unordered_is_a_multiset() -> None:
    cmp = Comparison(mode="unordered")
    assert compare([3, 1, 2], [1, 2, 3], cmp).equal
    out = compare([1, 1, 2], [1, 2, 2], cmp)
    assert not out.equal and "multiset" in (out.reason or "")


def test_set_ignores_duplicates() -> None:
    cmp = Comparison(mode="set")
    assert compare([1, 1, 2], [2, 1], cmp).equal
    assert not compare([1, 3], [1, 2], cmp).equal


def test_unordered_nested() -> None:
    cmp = Comparison(mode="unordered_nested")
    assert compare([[2, 1], [4, 3]], [[3, 4], [1, 2]], cmp).equal
    assert not compare([[1, 2]], [[1, 3]], cmp).equal


def test_non_collection_under_collection_mode() -> None:
    assert not compare(5, [5], Comparison(mode="unordered")).equal


def test_nan_equals_nan() -> None:
    assert compare(math.nan, math.nan, EXACT).equal


def test_dict_key_differences_are_reported() -> None:
    out = compare({"a": 1}, {"a": 1, "b": 2}, EXACT)
    assert not out.equal and "missing key 'b'" in (out.reason or "")


def test_first_difference_none_when_equal() -> None:
    assert first_difference({"x": (1, {2})}, {"x": (1, {2})}) is None


def test_canonical_digest_respects_mode() -> None:
    unordered = Comparison(mode="unordered")
    assert canonical_digest([1, 2, 3], unordered) == canonical_digest([3, 2, 1], unordered)
    assert canonical_digest([1, 2], EXACT) != canonical_digest([2, 1], EXACT)
    assert canonical_digest([1.0], Comparison(mode="float")) is None


def test_expected_error_uses_exception_hierarchy() -> None:
    err = {"type": "KeyError", "mro": ["KeyError", "LookupError", "Exception", "BaseException"], "message": "'x'"}
    assert check_expected_error(err, "LookupError").equal
    assert check_expected_error(err, "KeyError").equal
    assert not check_expected_error(err, "ValueError").equal
    assert not check_expected_error(None, "ValueError").equal
