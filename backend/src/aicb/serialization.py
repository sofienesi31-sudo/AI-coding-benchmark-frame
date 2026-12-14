"""Value encoding used between the host and the sandbox harness.

JSON cannot represent tuples, sets, non-string dict keys, bytes or non-finite floats.
Values crossing the sandbox boundary are therefore encoded into a tagged JSON form.

The sandbox harness (``sandbox/harness/aicb_harness.py``) contains an independent,
stdlib-only copy of ``encode``/``decode`` because the sandbox image must not depend on
this package. ``tests/test_serialization.py`` checks that both copies agree.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
from typing import Any

MARKERS = frozenset({"__tuple__", "__set__", "__dict__", "__bytes__", "__float__", "__repr__"})
MAX_DEPTH = 200


class EncodingError(ValueError):
    """Raised when a value cannot be encoded or decoded."""


def _sort_key(encoded: Any) -> str:
    return json.dumps(encoded, sort_keys=True, ensure_ascii=False)


def encode(value: Any, _depth: int = 0) -> Any:
    """Encode a Python value into tagged JSON-compatible data."""
    if _depth > MAX_DEPTH:
        raise EncodingError("value nested too deeply to encode")
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return {"__float__": "nan"}
        if math.isinf(value):
            return {"__float__": "inf" if value > 0 else "-inf"}
        return value
    if isinstance(value, list):
        return [encode(v, _depth + 1) for v in value]
    if isinstance(value, tuple):
        return {"__tuple__": [encode(v, _depth + 1) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {"__set__": sorted((encode(v, _depth + 1) for v in value), key=_sort_key)}
    if isinstance(value, dict):
        if all(isinstance(k, str) for k in value) and not (MARKERS & value.keys()):
            return {k: encode(v, _depth + 1) for k, v in value.items()}
        return {"__dict__": [[encode(k, _depth + 1), encode(v, _depth + 1)] for k, v in value.items()]}
    if isinstance(value, (bytes, bytearray)):
        return {"__bytes__": base64.b64encode(bytes(value)).decode("ascii")}
    return {"__repr__": repr(value)[:1000], "__type__": type(value).__name__}


def decode(data: Any, _depth: int = 0) -> Any:
    """Decode tagged JSON data back into Python values."""
    if _depth > MAX_DEPTH:
        raise EncodingError("value nested too deeply to decode")
    if data is None or isinstance(data, (bool, int, float, str)):
        return data
    if isinstance(data, list):
        return [decode(v, _depth + 1) for v in data]
    if isinstance(data, dict):
        if "__tuple__" in data:
            return tuple(decode(v, _depth + 1) for v in data["__tuple__"])
        if "__set__" in data:
            return {_hashable(decode(v, _depth + 1)) for v in data["__set__"]}
        if "__dict__" in data:
            return {_hashable(decode(k, _depth + 1)): decode(v, _depth + 1) for k, v in data["__dict__"]}
        if "__bytes__" in data:
            return base64.b64decode(data["__bytes__"])
        if "__float__" in data:
            return float(data["__float__"])
        if "__repr__" in data:
            return OpaqueValue(data["__repr__"], data.get("__type__", "object"))
        return {k: decode(v, _depth + 1) for k, v in data.items()}
    raise EncodingError(f"cannot decode value of type {type(data).__name__}")


def _hashable(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_hashable(v) for v in value)
    if isinstance(value, set):
        return frozenset(value)
    if isinstance(value, dict):
        return tuple(sorted(((k, _hashable(v)) for k, v in value.items()), key=repr))
    return value


class OpaqueValue:
    """A value the sandbox could not encode structurally; only its repr is known."""

    __slots__ = ("repr_text", "type_name")

    def __init__(self, repr_text: str, type_name: str) -> None:
        self.repr_text = repr_text
        self.type_name = type_name

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, OpaqueValue)
            and other.repr_text == self.repr_text
            and other.type_name == self.type_name
        )

    def __hash__(self) -> int:
        return hash((self.repr_text, self.type_name))

    def __repr__(self) -> str:
        return f"<{self.type_name}: {self.repr_text}>"


def canonical_json(data: Any) -> str:
    """Deterministic JSON text for already-encoded data."""
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_of(data: Any) -> str:
    return hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()


def to_display(data: Any, limit: int = 2000) -> str:
    """Short, human-readable rendering of encoded data for reports and the UI."""
    try:
        text = repr(decode(data))
    except EncodingError:
        text = canonical_json(data)
    return text if len(text) <= limit else text[: limit - 15] + f"... [{len(text)} chars]"
