"""Deterministic input generation for generated tests and performance workloads.

A small type-spec DSL describes argument shapes::

    {"int": [lo, hi]}                       integer in [lo, hi]
    {"float": [lo, hi], "round": 3}         float, optionally rounded
    {"bool": true}
    {"choice": [a, b, c]}
    {"const": value}
    {"str": {"alphabet": "lower", "len": [0, 10]}}
    {"list": {"of": SPEC, "len": [lo, hi], "unique": false, "sorted": false}}
    {"seq": [SPEC, SPEC, ...]}              fixed-length list (heterogeneous)
    {"dict": {"keys": SPEC, "values": SPEC, "len": [lo, hi]}}

Bounds may be the string ``"$n"`` (or ``"-$n"``, ``"$n*3"``, ``"$n/2"``), replaced by
the workload size. Two strategies use the same DSL: ``random`` (``random.Random(seed)``,
stable across Python 3.x) and ``hypothesis`` (derandomized, biased toward boundary
values). Generated inputs are frozen into the compiled dataset, so reproducibility does
not depend on Hypothesis' generation algorithm staying the same across releases.

Inputs that need internal consistency (a graph, a two-sum instance with exactly one
answer) use *named* generators registered below.
"""

from __future__ import annotations

import random
import re
import string
from collections.abc import Callable
from typing import Any

from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st
from hypothesis.strategies import SearchStrategy

from aicb.serialization import canonical_json, encode

UNICODE_SAMPLE = (
    "aeiouAEIOU"
    "éèêëàâäôöûüçñÉÀÇ"  # Latin-1 accented
    "ßøåæ"
    "αβγδεΩπσ"  # Greek
    "абвгдЖЯ"  # Cyrillic
    "中文字日本語한국"  # CJK / Hangul
    "́̈"  # combining marks
    "😀🎉👍🏽"  # emoji (incl. skin-tone modifier)
    " \t"
)

ALPHABETS: dict[str, str] = {
    "lower": string.ascii_lowercase,
    "upper": string.ascii_uppercase,
    "letters": string.ascii_letters,
    "digits": string.digits,
    "alnum": string.ascii_letters + string.digits,
    "ab": "ab",
    "abc": "abc",
    "binary": "01",
    "dna": "ACGT",
    "brackets": "()[]{}",
    "parens": "()",
    "words": string.ascii_lowercase[:6] + " ",
    "printable": string.ascii_letters + string.digits + string.punctuation + " ",
    "unicode": UNICODE_SAMPLE,
}

_N_RE = re.compile(r"^(-?)\$n(?:([*/])(\d+))?$")


class GeneratorError(ValueError):
    pass


def resolve_bound(value: Any, n: int | None) -> int | float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        match = _N_RE.match(value.strip())
        if match:
            if n is None:
                raise GeneratorError(f"bound {value!r} needs a workload size")
            sign, op, operand = match.groups()
            result: float = n
            if op == "*":
                result = n * int(operand)
            elif op == "/":
                result = n // int(operand)
            return -int(result) if sign else int(result)
    raise GeneratorError(f"invalid bound {value!r}")


def _alphabet(spec: dict[str, Any]) -> str:
    alpha = spec.get("alphabet", "lower")
    return ALPHABETS.get(alpha, alpha)


# --------------------------------------------------------------------------------------
# Random strategy
# --------------------------------------------------------------------------------------


def gen_value(spec: Any, rng: random.Random, n: int | None = None) -> Any:
    if not isinstance(spec, dict) or len(spec.keys() - {"round"}) != 1:
        raise GeneratorError(f"invalid DSL node {spec!r}")
    kind = next(k for k in spec if k != "round")
    body = spec[kind]
    if kind == "int":
        lo, hi = (int(resolve_bound(b, n)) for b in body)
        return rng.randint(lo, hi)
    if kind == "float":
        lo_f, hi_f = (float(resolve_bound(b, n)) for b in body)
        value = rng.uniform(lo_f, hi_f)
        return round(value, spec["round"]) if "round" in spec else value
    if kind == "bool":
        return rng.random() < 0.5
    if kind == "choice":
        return rng.choice(body)
    if kind == "const":
        return body
    if kind == "str":
        lo, hi = (int(resolve_bound(b, n)) for b in body.get("len", [0, 10]))
        alphabet = _alphabet(body)
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(lo, hi)))
    if kind == "list":
        lo, hi = (int(resolve_bound(b, n)) for b in body.get("len", [0, 10]))
        length = rng.randint(lo, hi)
        items: list[Any]
        if body.get("unique"):
            seen: dict[str, Any] = {}
            attempts = 0
            while len(seen) < length and attempts < length * 20 + 100:
                item = gen_value(body["of"], rng, n)
                seen.setdefault(canonical_json(encode(item)), item)
                attempts += 1
            items = list(seen.values())
        else:
            items = [gen_value(body["of"], rng, n) for _ in range(length)]
        if body.get("sorted"):
            items.sort(reverse=body["sorted"] == "desc")
        return items
    if kind == "seq":
        return [gen_value(s, rng, n) for s in body]
    if kind == "dict":
        lo, hi = (int(resolve_bound(b, n)) for b in body.get("len", [0, 5]))
        length = rng.randint(lo, hi)
        out: dict[Any, Any] = {}
        attempts = 0
        while len(out) < length and attempts < length * 20 + 50:
            out[gen_value(body["keys"], rng, n)] = gen_value(body["values"], rng, n)
            attempts += 1
        return out
    raise GeneratorError(f"unknown DSL kind {kind!r}")


# --------------------------------------------------------------------------------------
# Hypothesis strategy (same DSL)
# --------------------------------------------------------------------------------------


def _sort_values(values: list[Any], descending: bool) -> list[Any]:
    return sorted(values, reverse=descending)


def to_strategy(spec: Any) -> st.SearchStrategy[Any]:
    if not isinstance(spec, dict) or len(spec.keys() - {"round"}) != 1:
        raise GeneratorError(f"invalid DSL node {spec!r}")
    kind = next(k for k in spec if k != "round")
    body = spec[kind]
    if kind == "int":
        return st.integers(min_value=int(body[0]), max_value=int(body[1]))
    if kind == "float":
        floats = st.floats(min_value=float(body[0]), max_value=float(body[1]), allow_nan=False, allow_infinity=False)
        if "round" in spec:
            digits = spec["round"]
            return floats.map(lambda x: round(x, digits))
        return floats
    if kind == "bool":
        return st.booleans()
    if kind == "choice":
        return st.sampled_from(body)
    if kind == "const":
        return st.just(body)
    if kind == "str":
        lo, hi = body.get("len", [0, 10])
        return st.text(alphabet=_alphabet(body), min_size=int(lo), max_size=int(hi))
    if kind == "list":
        lo, hi = body.get("len", [0, 10])
        unique_by = (lambda x: canonical_json(encode(x))) if body.get("unique") else None
        lists: SearchStrategy[list[Any]] = st.lists(
            to_strategy(body["of"]), min_size=int(lo), max_size=int(hi), unique_by=unique_by
        )
        if body.get("sorted"):
            descending = body["sorted"] == "desc"
            return lists.map(lambda xs: _sort_values(xs, descending))
        return lists
    if kind == "seq":
        return st.tuples(*(to_strategy(s) for s in body)).map(list)
    if kind == "dict":
        lo, hi = body.get("len", [0, 5])
        return st.dictionaries(
            to_strategy(body["keys"]), to_strategy(body["values"]), min_size=int(lo), max_size=int(hi)
        )
    raise GeneratorError(f"unknown DSL kind {kind!r}")


def hypothesis_examples(arg_specs: list[Any], count: int) -> list[list[Any]]:
    """Draw up to ``count`` distinct argument lists, deterministically."""
    strategy = st.tuples(*(to_strategy(s) for s in arg_specs)).map(list)
    collected: dict[str, list[Any]] = {}

    @settings(
        max_examples=count * 3,
        derandomize=True,
        database=None,
        deadline=None,
        phases=[Phase.generate],
        suppress_health_check=list(HealthCheck),
    )
    @given(strategy)
    def _collect(example: list[Any]) -> None:
        if len(collected) < count:
            collected.setdefault(canonical_json(encode(example)), example)

    _collect()
    return list(collected.values())


# --------------------------------------------------------------------------------------
# Named generators for inputs with internal structure
# --------------------------------------------------------------------------------------

NamedGenerator = Callable[..., list[Any]]
NAMED: dict[str, NamedGenerator] = {}


def named(name: str) -> Callable[[NamedGenerator], NamedGenerator]:
    def register(fn: NamedGenerator) -> NamedGenerator:
        NAMED[name] = fn
        return fn

    return register


@named("two_sum")
def _two_sum(rng: random.Random, n: int = 20, lo: int = -1000, hi: int = 1000) -> list[Any]:
    """A list with exactly one pair summing to the target."""
    n = max(2, n)
    while True:
        nums = [rng.randint(lo, hi) for _ in range(n)]
        i, j = rng.sample(range(n), 2)
        target = nums[i] + nums[j]
        seen: dict[int, int] = {}
        pairs = 0
        for value in nums:
            pairs += seen.get(target - value, 0)
            seen[value] = seen.get(value, 0) + 1
        if pairs == 1:
            return [nums, target]
        lo, hi = lo * 2, hi * 2  # widen the range until the pair is unique


@named("sorted_with_target")
def _sorted_with_target(
    rng: random.Random, n: int = 20, lo: int = -1000, hi: int = 1000, present: float = 0.5
) -> list[Any]:
    nums = sorted(rng.sample(range(lo, hi), min(n, hi - lo)))
    if nums and rng.random() < present:
        return [nums, rng.choice(nums)]
    return [nums, rng.randint(lo - 5, hi + 5)]


@named("undirected_graph")
def _undirected_graph(rng: random.Random, n: int = 10, density: float = 0.2, connected: bool = False) -> list[Any]:
    edges: set[tuple[int, int]] = set()
    if connected:
        for v in range(1, n):
            edges.add((rng.randrange(v), v))
    for u in range(n):
        for v in range(u + 1, n):
            if rng.random() < density / max(1, n / 10):
                edges.add((u, v))
    edge_list = [list(e) for e in sorted(edges)]
    rng.shuffle(edge_list)
    return [n, edge_list]


@named("dag")
def _dag(rng: random.Random, n: int = 10, density: float = 0.2) -> list[Any]:
    order = list(range(n))
    rng.shuffle(order)
    edges = []
    for i in range(n):
        for j in range(i + 1, n):
            if rng.random() < density / max(1, n / 10):
                edges.append([order[i], order[j]])
    rng.shuffle(edges)
    return [n, edges]


@named("weighted_graph")
def _weighted_graph(rng: random.Random, n: int = 10, extra_edges: int = 15, max_w: int = 20) -> list[Any]:
    edges: dict[tuple[int, int], int] = {}
    for v in range(1, n):
        u = rng.randrange(v)
        edges[(u, v)] = rng.randint(1, max_w)
    for _ in range(extra_edges):
        u, v = rng.randrange(n), rng.randrange(n)
        if u != v:
            edges[(u, v)] = rng.randint(1, max_w)
    edge_list = [[u, v, w] for (u, v), w in edges.items()]
    rng.shuffle(edge_list)
    return [n, edge_list, 0]


@named("grid")
def _grid(rng: random.Random, rows: int = 6, cols: int = 6, p: float = 0.4) -> list[Any]:
    return [[["1" if rng.random() < p else "0" for _ in range(cols)] for _ in range(rows)]]


@named("intervals")
def _intervals(rng: random.Random, n: int = 10, span: int = 100) -> list[Any]:
    out = []
    for _ in range(n):
        a = rng.randint(0, span)
        out.append([a, a + rng.randint(0, span // 5)])
    return [out]


@named("bst_level_order")
def _bst_level_order(rng: random.Random, n: int = 10, lo: int = -100, hi: int = 100) -> list[Any]:
    """Level-order list (None for missing children) of a random BST."""
    values = rng.sample(range(lo, hi), min(n, hi - lo))
    root: list[Any] | None = None
    nodes: dict[int, list[Any]] = {}

    for value in values:
        node: list[Any] = [value, None, None]
        nodes[id(node)] = node
        if root is None:
            root = node
            continue
        cur = root
        while True:
            idx = 1 if value < cur[0] else 2
            if cur[idx] is None:
                cur[idx] = node
                break
            cur = cur[idx]
    return [_level_order(root)]


@named("random_tree_level_order")
def _random_tree(rng: random.Random, n: int = 10, lo: int = -50, hi: int = 50) -> list[Any]:
    if n == 0:
        return [[]]
    root: list[Any] = [rng.randint(lo, hi), None, None]
    slots = [(root, 1), (root, 2)]
    for _ in range(n - 1):
        parent, idx = slots.pop(rng.randrange(len(slots)))
        child: list[Any] = [rng.randint(lo, hi), None, None]
        parent[idx] = child
        slots.extend([(child, 1), (child, 2)])
    return [_level_order(root)]


def _level_order(root: list[Any] | None) -> list[Any]:
    out: list[Any] = []
    queue = [root]
    while queue:
        node = queue.pop(0)
        if node is None:
            out.append(None)
            continue
        out.append(node[0])
        queue.extend([node[1], node[2]])
    while out and out[-1] is None:
        out.pop()
    return out


@named("csv_rows")
def _csv_rows(rng: random.Random, n: int = 10) -> list[Any]:
    names = ["Ana", "Bo", "Chen", "Dee", "Émile", "Farah", 'O"Neil', "Lee, Jr."]
    cities = ["Oslo", "Lima", "Kyiv", "São Paulo", "New York, NY"]
    lines = ["name,city,amount"]
    for _ in range(n):
        name = rng.choice(names)
        city = rng.choice(cities)
        amount = f"{rng.randint(0, 9999) / 100:.2f}"
        fields = []
        for field in (name, city, amount):
            if any(c in field for c in ',"\n'):
                field = '"' + field.replace('"', '""') + '"'
            fields.append(field)
        lines.append(",".join(fields))
    return ["\n".join(lines) + "\n"]


@named("nested_dict")
def _nested_dict(rng: random.Random, depth: int = 3, width: int = 3) -> list[Any]:
    def build(d: int) -> Any:
        if d == 0 or rng.random() < 0.25:
            return rng.choice([rng.randint(-9, 9), "x", None, True, [1, 2]])
        return {rng.choice("abcdefg") + str(i): build(d - 1) for i in range(rng.randint(0, width))}

    return [build(depth)]


def _queries(rng: random.Random, n: int, q: int) -> list[list[int]]:
    out = []
    for _ in range(q):
        lo = rng.randrange(n)
        out.append([lo, rng.randrange(lo, n)])
    return out


@named("range_queries")
def _range_queries(rng: random.Random, n: int = 10, q: int = 5) -> list[Any]:
    size = rng.randint(1, n)
    return [[rng.randint(-20, 20) for _ in range(size)], _queries(rng, size, rng.randint(0, q))]


@named("perf_range_queries")
def _perf_range_queries(rng: random.Random, n: int) -> list[Any]:
    return [[rng.randint(-1000, 1000) for _ in range(n)], _queries(rng, n, n)]


@named("perf_matrices")
def _perf_matrices(rng: random.Random, n: int) -> list[Any]:
    def matrix() -> list[list[int]]:
        return [[rng.randint(-9, 9) for _ in range(n)] for _ in range(n)]

    return [matrix(), matrix()]


@named("perf_lru_ops")
def _perf_lru_ops(rng: random.Random, n: int) -> list[Any]:
    capacity = max(1, n // 10)
    keys = max(2, n // 5)
    ops: list[Any] = []
    for _ in range(n):
        key = rng.randrange(keys)
        ops.append(["get", [key]] if rng.random() < 0.5 else ["put", [key, rng.randint(0, 99)]])
    return [[capacity], ops]


@named("nested_list")
def _nested_list(rng: random.Random, depth: int = 4, width: int = 4) -> list[Any]:
    def build(d: int) -> list[Any]:
        out: list[Any] = []
        for _ in range(rng.randint(0, width)):
            if d > 0 and rng.random() < 0.4:
                out.append(build(d - 1))
            else:
                out.append(rng.choice([rng.randint(-9, 9), "s", "ab", None, True]))
        return out

    return [build(depth)]


@named("perf_two_sum")
def _perf_two_sum(rng: random.Random, n: int) -> list[Any]:
    # Answer pair placed at the end: worst case for naive scans. Uniqueness by
    # construction: fillers are multiples of 4, the pair values are 1 (mod 4), so
    # only the pair sums to a value that is 2 (mod 4).
    fillers = [4 * v for v in rng.sample(range(-10 * n, 10 * n), n - 2)]
    a, b = 4 * rng.randint(-n, n) + 1, 4 * rng.randint(-n, n) + 1
    return [[*fillers, a, b], a + b]


@named("perf_graph")
def _perf_graph(rng: random.Random, n: int, avg_degree: int = 3) -> list[Any]:
    edges = []
    for v in range(1, n):
        edges.append([rng.randrange(v), v])
    for _ in range(n * (avg_degree - 1) // 2):
        u, v = rng.randrange(n), rng.randrange(n)
        if u != v:
            edges.append([u, v])
    return [n, edges]


@named("perf_weighted_graph")
def _perf_weighted_graph(rng: random.Random, n: int, avg_degree: int = 4) -> list[Any]:
    return _weighted_graph(rng, n=n, extra_edges=n * avg_degree // 2, max_w=100)


@named("perf_dag")
def _perf_dag(rng: random.Random, n: int, avg_degree: int = 3) -> list[Any]:
    order = list(range(n))
    rng.shuffle(order)
    edges = []
    for _ in range(n * avg_degree // 2):
        i, j = sorted(rng.sample(range(n), 2))
        edges.append([order[i], order[j]])
    return [n, edges]


@named("perf_bst")
def _perf_bst(rng: random.Random, n: int) -> list[Any]:
    return _bst_level_order(rng, n=n, lo=-10 * n, hi=10 * n)


@named("perf_intervals")
def _perf_intervals(rng: random.Random, n: int) -> list[Any]:
    return _intervals(rng, n=n, span=10 * n)


@named("perf_csv")
def _perf_csv(rng: random.Random, n: int) -> list[Any]:
    return _csv_rows(rng, n=n)


@named("perf_text")
def _perf_text(rng: random.Random, n: int, vocab: int = 500) -> list[Any]:
    words = ["".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(2, 8))) for _ in range(vocab)]
    return [" ".join(rng.choice(words) for _ in range(n))]


@named("perf_sorted_with_target")
def _perf_sorted_with_target(rng: random.Random, n: int) -> list[Any]:
    nums = sorted(rng.sample(range(-10 * n, 10 * n), n))
    return [nums, nums[-1] + 1]  # absent target: forces a full search


@named("skewed_tree")
def _skewed_tree(rng: random.Random, n: int = 1500) -> list[Any]:
    """Right-skewed tree of depth n in level-order form: [1, None, 2, None, 3, ...]."""
    out: list[Any] = []
    for i in range(1, n + 1):
        out.extend([i, None])
    return [out[:-1]]


@named("perf_grid")
def _perf_grid(rng: random.Random, n: int, p: float = 0.45) -> list[Any]:
    side = max(1, int(n**0.5))
    return _grid(rng, rows=side, cols=side, p=p)


@named("perf_queue_ops")
def _perf_queue_ops(rng: random.Random, n: int) -> list[Any]:
    ops: list[Any] = [["push", [i]] for i in range(n)] + [["pop", []] for _ in range(n)]
    return [[], ops]


@named("perf_rotated")
def _perf_rotated(rng: random.Random, n: int) -> list[Any]:
    values = sorted(rng.sample(range(-10 * n, 10 * n), n))
    pivot = rng.randrange(n)
    return [values[pivot:] + values[:pivot], 10 * n + 1]  # absent target


@named("perf_graph_path")
def _perf_graph_path(rng: random.Random, n: int) -> list[Any]:
    count, edges = _perf_graph(rng, n=n)
    return [count, edges, 0, n - 1]


def run_named(name: str, rng: random.Random, params: dict[str, Any], n: int | None = None) -> list[Any]:
    if name not in NAMED:
        raise GeneratorError(f"unknown named generator {name!r}")
    kwargs = dict(params)
    if n is not None:
        kwargs["n"] = n
    return NAMED[name](rng, **kwargs)


def generate_args(
    *,
    args: list[Any] | None,
    named_gen: str | None,
    params: dict[str, Any],
    rng: random.Random,
    n: int | None = None,
) -> list[Any]:
    if named_gen is not None:
        return run_named(named_gen, rng, params, n)
    assert args is not None
    return [gen_value(spec, rng, n) for spec in args]
