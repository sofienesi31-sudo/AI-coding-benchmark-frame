"""Tagged JSON encoding: values must survive the sandbox boundary unchanged."""

from __future__ import annotations

import importlib.util
import json
import math

import pytest

from aicb.config import HARNESS_DIR
from aicb.serialization import canonical_json, decode, encode, sha256_of, to_display

spec = importlib.util.spec_from_file_location("aicb_harness_under_test", HARNESS_DIR / "aicb_harness.py")
assert spec and spec.loader
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)

VALUES = [
    None,
    True,
    0,
    -7,
    10**30,
    1.5,
    "",
    "héllo wörld ✓ 漢字 🙂",
    [1, [2, [3, []]]],
    (1, "a", (2.5, None)),
    {1, 2, 3},
    frozenset({"x"}),
    {"a": 1, "b": [1, 2]},
    {1: "int key", (1, 2): "tuple key"},
    b"\x00\xffbytes",
    [(), set(), {}],
]


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_roundtrip(value: object) -> None:
    encoded = encode(value)
    json.dumps(encoded)  # must be plain JSON
    assert decode(json.loads(json.dumps(encoded))) == value


@pytest.mark.parametrize("value", [math.inf, -math.inf])
def test_infinities_roundtrip(value: float) -> None:
    assert decode(encode(value)) == value


def test_nan_roundtrip() -> None:
    assert math.isnan(decode(encode(math.nan)))


def test_types_are_preserved() -> None:
    assert isinstance(decode(encode((1, 2))), tuple)
    assert isinstance(decode(encode({1})), set)
    assert decode(encode([1, 2])) == [1, 2] and isinstance(decode(encode([1, 2])), list)


def test_set_encoding_is_order_independent() -> None:
    assert canonical_json(encode({3, 1, 2})) == canonical_json(encode({2, 3, 1}))
    assert sha256_of(encode({"b", "a"})) == sha256_of(encode({"a", "b"}))


def test_unknown_objects_become_repr_markers() -> None:
    class Thing:
        def __repr__(self) -> str:
            return "<Thing>"

    encoded = encode(Thing())
    assert encoded["__repr__"] == "<Thing>"


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_harness_and_host_encodings_agree(value: object) -> None:
    """The harness keeps an independent copy of the encoder; both must agree byte for byte."""
    assert canonical_json(harness.encode(value)) == canonical_json(encode(value))
    assert harness.decode(encode(value)) == value


def test_display_is_truncated() -> None:
    text = to_display(encode(list(range(10_000))), limit=200)
    assert len(text) <= 220
