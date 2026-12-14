# Methodology

This document defines what the benchmark measures, how, and what the numbers do
**not** mean. Every formula here is the one in `backend/src/aicb/scoring/scorer.py`
(scoring config version `1.0`). The active configuration is stored with each
evaluation and written into every report.

## 1. Principles

1. **Passing tests is evidence, not proof.** A candidate that passes every test
   is reported as "passed N of N tests", never as "correct". Tests sample the
   input space; a bug outside the sample stays invisible.
2. **Evidence types stay separate.** Functional tests, coverage, performance,
   memory, static analysis and human judgment are stored and reported as
   separate components. A composite score exists only to order candidates
   inside a tier, and its formula and weights are published with it.
3. **A critically failing candidate never ranks as correct.** Ranking is tiered
   first; the composite cannot lift a candidate across a tier boundary.
4. **No inferred Big-O.** Growth is fitted from repeated measurements at several
   input sizes and reported as an empirical exponent with its fit quality.
5. **Nothing is fabricated.** Reports are generated from stored measurements.
   Missing evidence is shown as missing (`null`, "no score"), never estimated.

## 2. Dataset

| | |
|---|---|
| Tasks | 100 in 5 categories: data structures 30, algorithms 25, Python fundamentals 18, data processing 15, advanced Python 12 |
| Difficulty | 38 easy, 56 medium, 6 hard |
| Test cases | 2,105 in v1.0.0 (public examples, hidden authored tests, generated tests) |
| Candidates | 298, of which 163 are deliberately flawed |
| Origin | **All tasks and candidates are synthetic**, written for this benchmark. No candidate is presented as the output of a real model. |

### 2.1 Candidate kinds

| Kind | Meaning | Expected outcome |
|---|---|---|
| `correct` | Solves the task within its constraints | passes every test |
| `inefficient` | Correct results, worse complexity | passes functional tests (may time out on the largest); scores low on performance |
| `edge_case_bug` | Correct on typical input, wrong on a boundary | fails at least one test |
| `incorrect_assumption` | Assumes something the spec does not guarantee (sorted input, unique values, ASCII…) | fails at least one test |
| `poor_error_handling` | Wrong or missing behaviour on invalid input | fails at least one test |
| `maintainability` | Correct but hard to read/maintain | passes every test; lower static-quality and human-review scores |

Each candidate's kind, title and rationale (why it is in the benchmark and what
it should trigger) are stored in `candidate_identities`, separately from the
code, and are never shown to reviewers.

**Known-bug detection is tested.** `pytest -m slow` (and `aicb dataset verify-candidates`)
runs all 298 candidates through the sandbox and fails unless every flawed
candidate fails at least one test, every `correct`/`maintainability` candidate
passes every test, and `inefficient` candidates only ever fail by timeout.

### 2.2 Expected values

Each test case records where its expected value came from (`expected_source`):

* **`authored`**: written by hand in the task YAML. At build time the
  reference implementation runs in the sandbox, and **the build fails if it
  disagrees with any authored value**.
* **`reference`**: for generated inputs, computed by running the reference
  implementation in the sandbox at build time (differential testing).

*Limitation:* a bug shared by the reference and a candidate is invisible to
generated tests. Authored tests for the known failure patterns of each task
reduce, but do not remove, this risk.

### 2.3 Generated and property-style tests

Inputs are generated on the host from a small type DSL, either with a seeded
`random.Random` (`random` tag) or with Hypothesis in derandomized mode (`property`
tag; biased toward boundary values). Generated inputs are **frozen into the
compiled dataset**, so a run never depends on the Hypothesis version. Edge-case
families are tagged: `empty`, `boundary`, `single`, `duplicates`, `negative`,
`large`, `invalid`, `unicode`, `whitespace`, `precision`, `overflow`, `nested`,
`cycle`, `disconnected`, `ordering`, `stateful`, `regression`.

### 2.4 Versioning

`aicb dataset build --version X.Y.Z` writes `dataset/compiled/dataset-vX.Y.Z.json`
with a SHA-256 per task and for the whole dataset. Importing the same version
with different content is refused (`409 conflict`). Every run records the
dataset version it used.

## 3. Functional testing

For each test the sandbox returns the raw (encoded) return value or the raised
exception; **comparison happens on the host**, so expected values never enter
the container. Each result records: test id, input, expected, actual, status,
error type and line, duration and peak traced memory.

| Status | Meaning |
|---|---|
| `passed` | output equals the expected value under the task's comparison mode |
| `failed` | returned a different value |
| `error` | raised an unexpected exception (including `SystemExit`) |
| `wrong_exception` / `missing_exception` | an error was expected and a different one / none was raised |
| `timeout` | exceeded the per-test wall-clock or CPU limit |
| `memory_error` | exceeded the per-test memory limit |
| `crashed` | the test process died (signal, abnormal exit) |
| `skipped` | not executed (safe mode) |

Comparison modes: `exact` (`bool` ≠ `int`; tuples and lists are
interchangeable because YAML has no tuples; NaN equals NaN), `float`
(`math.isclose` with the task's `rel_tol`/`abs_tol`), `unordered` (multiset),
`unordered_nested`, `set`. Expected exceptions match by class hierarchy.

Tests flagged `critical` cover the core contract of the task (the known failure
patterns). Every test runs in a forked child process, so a hang or crash in one
test cannot affect the next.

## 4. Coverage

Line coverage of the candidate is collected inside the sandbox with
`sys.monitoring` across the whole suite. It measures **how much of the
candidate the tests exercised**, which tells you how strong the evidence is. It
says nothing about whether those lines are correct.

## 5. Performance and memory

* Workloads at sizes such as n = 100 / 1,000 / 10,000 / 100,000 are generated
  deterministically from the task seed; the SHA-256 of each input is stored in
  the compiled dataset.
* Each workload runs **`repeats` times** (default 5) after one warm-up, timed
  with `time.perf_counter`. Reported per size: median, min, max, mean, standard
  deviation, IQR, coefficient of variation. `noisy` is set when CV > 25%, and
  `below_resolution` when the median is under 0.05 ms.
* Peak memory comes from a **separate run** under `tracemalloc`, so tracing
  overhead never inflates the timings.
* The output of every workload is hashed (order-insensitively where the
  comparison mode allows) and **verified against the reference output**. Timings
  of a candidate whose output differs are not compared.
* Workloads run in increasing size; after a timeout or memory failure the larger
  sizes are skipped rather than burning the budget again.

**Growth estimate.** A least-squares fit of `log(time) = k·log(n) + c` over the
sizes with reliable timings (≥ 0.05 ms) gives the exponent `k` and R². Labels:
`k < 0.25` flat · `< 0.75` sub-linear · `< 1.25` approximately linear (n log n is
indistinguishable at these ranges) · `< 1.75` between linear and quadratic ·
`< 2.4` approximately quadratic · otherwise super-quadratic. A fit from only two
points carries a caveat. **This is an empirical description of one run, not a
proof of asymptotic complexity.**

Timings are only compared within a run: the reference implementation runs in
the same run and container configuration, and scores use the
candidate/reference ratio.

## 6. Static analysis

Runs on the host against a temporary copy of the source. Candidate code is never
imported or executed for analysis.

| Tool | What it contributes |
|---|---|
| ruff | lint and style findings (bug-prone patterns are `warning`, syntax-level problems `error`, the rest `style`) |
| mypy | type errors (`error`) and notes |
| radon | cyclomatic complexity per function, maintainability index, raw and Halstead metrics |
| bandit | security findings with `low` / `medium` / `high` severity |

Each finding stores tool, rule, severity, message and line. **Style findings are
never counted as functional failures**; they only affect the static-quality
component.

## 7. Human review

### 7.1 Rubric (version 1.0)

Eight criteria, each scored 1–5 against written anchors, each **requiring a
justification** (≥ 10 characters) and optionally evidence (line numbers, a
failing input):

| Criterion | Question |
|---|---|
| Functional correctness | Does the code do what the specification asks, for all valid inputs? |
| Edge-case handling | Empty, single, duplicates, negatives, extremes, unicode? |
| Error handling | Invalid input rejected as specified, with the right exception? |
| Efficiency | Appropriate complexity class and constant factors? |
| Readability | Clear names, structure, flow? |
| Maintainability | Easy to change safely; small focused units; no duplication? |
| Idiomatic Python | Uses the language and standard library well? |
| Robustness & safety | No hidden global state, mutation of inputs, unsafe constructs? |

### 7.2 Blinding

* Reviewers see candidates only as **"Solution A", "Solution B", …**. The order
  is shuffled **per reviewer and task** from an HMAC of (task, reviewer, secret
  salt), so position bias does not accumulate on one candidate.
* Candidate names, kinds, origins and all automated results are hidden from the
  reviewer role; the API refuses reviewers access to the solutions and results
  endpoints.
* Pairwise comparisons cover every pair once, in a random A/B orientation,
  with five choices: **A better · B better · equivalent · both poor ·
  insufficient evidence**. A pair must be submitted in the orientation shown.

### 7.3 Aggregation

Per criterion: mean, standard deviation, min, max, n. Inter-reviewer agreement
over shared criteria: exact-agreement rate, within-one rate, mean absolute
difference. Pairwise: wins, losses, ties, "both poor", "insufficient evidence"
and a win rate where ties count ½ and "both poor" / "insufficient evidence" are
excluded.

## 8. Scoring

### 8.1 Tiers (decided first)

| Tier | Rule |
|---|---|
| `all_passed` | every executed test passed |
| `partial` | only non-critical tests failed **and** the weighted pass rate ≥ 50% |
| `critical_failure` | a critical test failed, or weighted pass rate < 50%, or syntax error / missing entry point, or the whole job exceeded its time budget |
| `not_evaluable` | no functional evidence: safe mode, sandbox infrastructure error |

Weighted pass rate: critical tests count `2.0`, others `1.0`.

### 8.2 Components (0–100, or `null` when there is no evidence)

| Component | Default weight | Formula |
|---|---|---|
| correctness | 0.45 | 100 × weighted pass rate |
| performance | 0.15 | per size: ratio r = median_candidate / median_reference; score 100 if r ≤ 1.25, else `100·(1 − log10(r/1.25)/2)` (−50 points per 10×, 0 at 125×), 0 if the candidate failed where the reference completed; sizes weighted by index (larger sizes weigh more) |
| memory | 0.05 | same as performance on peak traced memory, free ratio 1.5 |
| static_quality | 0.10 | 100 − deductions: error 15, warning 5, style 1, bandit high 20 / medium 10 / low 3; plus 3 per cyclomatic-complexity point above 10 |
| coverage | 0.05 | 100 × line-coverage ratio |
| human_review | 0.20 | (mean rubric score − 1) / 4 × 100 |

### 8.3 Composite and ranking

The composite is the weighted mean over the components **that have a score**,
renormalized over their weights. Missing components are listed in the
explanation (for example "Composite renormalised over correctness, performance;
missing: human_review"). `not_evaluable` candidates get no composite.

Candidates of a task are sorted by tier, then by composite. Each scored
candidate carries a plain-language explanation: the tier reason, every
component with its score and weight, and what was missing.

Human reviews submitted after a run can be folded in with
`POST /benchmark/runs/{id}/rescore`. This re-scores from the stored evidence
without re-executing anything.

## 9. Limitations

* Tests sample the input space; passing all of them does not prove correctness.
* Generated expected values come from the reference implementation
  (differential testing).
* Timings depend on the machine and its load, and come from a container sharing
  the host CPU. Compare candidates within one run only.
* `tracemalloc` sees Python allocations only, not C-extension or interpreter
  overhead.
* Coverage is line coverage, not branch or path coverage.
* The candidate runs in the same process as the harness inside the container,
  so a malicious candidate could forge its own timing numbers (it cannot see
  expected values). The container wall-clock time is recorded as a cross-check.
* All candidates are synthetic. Rates such as "flawed candidates detected"
  describe this dataset, not any real model.
* Human-review scores depend on the reviewers; agreement statistics are
  reported so their reliability can be judged.
