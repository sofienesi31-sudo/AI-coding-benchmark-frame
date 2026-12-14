# Architecture

This document describes how `ai-coding-benchmark` is put together and why. It is
written for reviewers who want to judge whether the evaluation results can be
trusted, not only for contributors.

## 1. Design goals

| Goal | Consequence in the design |
|---|---|
| Untrusted code never runs in the API process | The API only *enqueues* runs. A worker drives the **sandbox executor**, which starts one disposable Docker container per candidate. |
| Results are reproducible | The dataset is compiled into an immutable, content-hashed **dataset version**. Generated test inputs are frozen into that version, not regenerated on every run. Every run records the dataset hash, sandbox image, limits and host info. |
| Evidence types stay separate | Functional tests, static analysis, performance measurements and human judgments are stored in separate tables and reported in separate sections. A composite score is optional and its formula is part of the report. |
| No over-claiming | Reports carry a `limitations` list. Passing tests is reported as "passed N of M tests", never "correct". Complexity is reported as an empirical growth estimate with its fit quality, never as a proven Big-O. |
| Hidden tests stay hidden | Expected values never enter the sandbox. The container returns raw outputs; comparison happens on the host. Hidden inputs are only returned by the API to admins. |

## 2. High-level component diagram

```mermaid
flowchart LR
    subgraph Browser
        UI[React dashboard<br/>Vite + TS + Tailwind + Recharts]
    end

    subgraph Backend["Backend (trusted)"]
        API[FastAPI app<br/>auth, validation, pagination]
        DB[(PostgreSQL / SQLite)]
        W[Worker<br/>run orchestrator]
        SA[Static analysis<br/>ruff · mypy · radon · bandit<br/>parse-only, never imports code]
        SC[Scoring + reports<br/>JSON · CSV · HTML]
    end

    subgraph Sandbox["Sandbox (untrusted)"]
        C1[[Container per candidate<br/>--network none, non-root,<br/>read-only rootfs, cgroup limits]]
        H[aicb_harness.py<br/>fork per test, rlimits,<br/>timing + tracemalloc]
    end

    UI -- REST/JSON --> API
    API <--> DB
    API -- enqueue run --> DB
    W -- poll queued runs --> DB
    W -- job JSON on stdin --> C1
    C1 --> H
    H -- raw outputs + measurements on stdout --> W
    W --> SA
    W -- compare on host, store --> DB
    API --> SC
```

The API container never needs the Docker socket. Only the worker does (see
`SECURITY.md` for why that is still a privileged component and how to reduce
the risk with rootless Docker or gVisor).

## 3. Evaluation pipeline

```mermaid
sequenceDiagram
    participant API
    participant Worker
    participant Static as Static analysis (host)
    participant Box as Sandbox container
    participant DB

    API->>DB: BenchmarkRun(status=queued)
    Worker->>DB: claim run
    loop each candidate
        Worker->>Worker: syntax + structure check (ast.parse, entry point present)
        Worker->>Static: ruff, mypy, radon, bandit on a temp copy of the source
        Worker->>Box: job = {code, invocation, test inputs, perf workloads, limits}
        Box-->>Worker: per-test outputs, errors, durations, peak memory, coverage lines
        Worker->>Worker: compare outputs with expected values (host side)
        Worker->>Worker: performance statistics, growth estimate, output-hash verification
        Worker->>DB: TestResults, PerformanceResults, StaticAnalysisResults
    end
    Worker->>Worker: tiered scoring against the reference baseline
    Worker->>DB: scores + explanations, status=completed
    API->>DB: on request: JSON / CSV / HTML EvaluationReport built from stored rows
```

### 3.1 Stages and what each one proves

| Stage | Tool | Produces | Does **not** prove |
|---|---|---|---|
| Syntax / structure | `ast.parse` | parse errors, missing entry point | anything about behaviour |
| Functional tests | sandbox harness + host comparators | per-test pass/fail, error type, duration | absence of bugs outside the tested inputs |
| Coverage | `sys.monitoring` in the harness | lines of the candidate executed by the suite | that executed lines are correct |
| Performance | `time.perf_counter`, repeated runs | median/min/max/stdev per input size | asymptotic complexity |
| Memory | `tracemalloc` (separate run) | peak traced Python allocations | RSS, C-extension memory |
| Static analysis | ruff, mypy, radon, bandit | findings with tool, rule, severity, line | runtime behaviour |
| Human review | rubric, blinded pairwise comparison | 1–5 scores with written justification | — (it is a judgment, stored as one) |

## 4. The sandbox protocol

The harness (`backend/src/aicb/sandbox/harness/aicb_harness.py`) is a single
stdlib-only file baked into the sandbox image. It is deliberately small so it
can be audited.

**Input (stdin, JSON):**

```json
{
  "protocol": 1,
  "candidate_code": "def two_sum(nums, target): ...",
  "invocation": {"kind": "function", "entry_point": "two_sum",
                  "arg_adapters": [], "result_adapter": null, "driver_code": null},
  "tests": [{"id": "hidden-03", "args": [[3, 3], 6], "kwargs": {}, "timeout_s": 2.0}],
  "perf": [{"id": "n=1000", "args": [...], "repeats": 5, "timeout_s": 10.0}],
  "limits": {"memory_mb": 256},
  "collect_coverage": true
}
```

**Output (stdout, JSON):** for each test: `status` (`ok`, `error`, `timeout`,
`memory_error`, `crashed`), the encoded return value, the exception type and
its MRO names, a truncated traceback, `duration_ms`, `peak_memory_bytes`; for
each performance workload: per-repeat timings, a separate traced-memory run and
the encoded output of the first repeat; and the set of executed candidate lines.

**Why compare on the host?** If expected values were sent into the container, a
candidate could read them from memory and print them. Keeping them on the host
means a candidate can only "pass" by producing the right answers. A malicious
candidate *can* still forge its own timing numbers, because it runs in the same
process as the harness. The worker therefore also records the container wall
clock time as a cross-check, and `SECURITY.md` lists this as a known limitation.

**Per-test isolation.** The harness imports the candidate once and then forks a
child process per test. Each child sets `RLIMIT_AS` and `RLIMIT_CPU`, runs the
test and reports through a pipe. The parent kills a child that exceeds its
wall-clock timeout. So one infinite loop or crash fails one test, not the whole
suite, and global state cannot leak from one test into the next. The container
itself has a hard timeout enforced from the host with `docker kill`.

## 5. Dataset model

```
dataset/
  tasks/<group>.yaml             # human-authored source of truth (a1_arrays.yaml, b2_dp_greedy.yaml, ...)
  compiled/dataset-v<ver>.json   # build output: all cases expanded, expected values filled, content hash
```

A task contains metadata (id, title, category, difficulty, specs, constraints,
expected behaviour, known failure patterns), an `invocation` spec, a comparison
mode, public examples, hidden tests, generated-test specs, a performance
workload spec, a reference implementation and its candidate solutions.

**Expected values** come from two sources, recorded per test case:

* `authored` — written by hand in the YAML. The build fails if the reference
  implementation disagrees with any authored value.
* `reference` — for generated (random / Hypothesis) inputs, computed by running
  the reference implementation **in the sandbox** at build time. This is
  differential testing; its limitation (a shared bug in the reference would be
  invisible) is stated in `METHODOLOGY.md`.

Generated inputs are produced on the host from a small type-spec DSL, either
with a seeded `random.Random` or with Hypothesis in derandomized mode (which is
biased toward boundary values such as empty lists and extreme integers). They
are frozen into the compiled version, so a run is reproducible even if
Hypothesis changes its generation strategy in a later release.

## 6. Database schema

```mermaid
erDiagram
    users ||--o{ human_reviews : writes
    dataset_versions ||--o{ tasks : contains
    tasks ||--o{ test_cases : has
    tasks ||--o{ candidate_solutions : has
    candidate_solutions ||--|| candidate_identities : "identity (kept separate)"
    benchmark_runs }o--|| dataset_versions : uses
    benchmark_runs ||--o{ candidate_evaluations : contains
    candidate_evaluations }o--|| candidate_solutions : evaluates
    candidate_evaluations ||--o{ test_results : has
    candidate_evaluations ||--o{ performance_results : has
    candidate_evaluations ||--o{ static_analysis_results : has
    benchmark_runs ||--o{ evaluation_reports : "exported as"
    human_reviews }o--|| candidate_solutions : "scores (blinded)"
    human_reviews ||--|{ review_scores : "one per criterion"
    pairwise_comparisons }o--|| tasks : about
```

All primary keys are UUIDs. Natural keys (`task_key` such as `TASK-001`,
`candidate_key`) are unique per dataset version. Every table has `created_at`;
mutable tables have `updated_at`. Check constraints enforce score ranges (1–5)
and enumerations.

Candidate **identity** (origin model, author, the documented reason a flawed
candidate was included) lives in `candidate_identities`, not next to the code.
Review endpoints return blinded labels (`Solution A`, `Solution B`), shuffled
per reviewer; reviewers cannot call the solution or result endpoints, and only
admins and viewers see the unblinded review summary.

## 7. Scoring

Six component scores, each in `0–100` or `null` when not measured:
functional correctness, test coverage (evidence strength), performance, memory
efficiency, static quality, human review. Ranking is **tiered first**:

1. `all_passed`: passes every test
2. `partial`: fails only non-critical tests, weighted pass rate ≥ 50%
3. `critical_failure`: fails a critical test, or most tests, or has a syntax
   error / missing entry point, or exceeded the job time budget
4. `not_evaluable`: no functional evidence (safe mode, sandbox infrastructure error)

The weighted composite only orders candidates *within* a tier, so a fast,
readable but wrong candidate can never outrank a correct one. Weights are
configurable and the active weights are written into every report. Formulas
are in `METHODOLOGY.md`.

## 8. Execution modes

| Mode | Runs candidate code? | Use |
|---|---|---|
| `docker` (default) | Yes, in isolated containers | normal operation |
| `safe` | **No.** Tests are reported as `skipped`; static analysis still runs | machines without Docker, public demos |
| `unsafe-local` | Yes, in a plain subprocess with scrubbed env and rlimits — **not a sandbox** | harness development on Linux with trusted, repo-owned code only; refused when `AICB_ENV=production` |

## 9. Repository layout

```
backend/
  src/aicb/
    config.py            settings (pydantic-settings, AICB_* env vars)
    serialization.py     value encoding shared by host and harness protocol
    dataset/             schema, YAML loader, generators, compiler, versioning
    engine/              comparators, job building, evaluator orchestration
    sandbox/             executors (docker, safe, unsafe-local) + harness/ (image contents)
    analysis/            static analysis adapters
    perf/                statistics and growth estimation
    review/              rubric definition, blinding
    scoring/             configurable scoring and tiering
    reports/             JSON / CSV / HTML exporters
    db/                  SQLAlchemy models, session, dataset import
    api/                 FastAPI app, auth, routers
    worker.py            queue consumer
    cli.py               `aicb` command line
  tests/
dataset/                 task sources + compiled versions
frontend/                React dashboard
docs/screenshots/        dashboard screenshots
reports/samples/         reports generated by a real run (not hand-written)
docker-compose.yml       postgres, api, worker, web (nginx), sandbox image
.github/workflows/ci.yml lint, types, tests (SQLite + PostgreSQL), known-bug sweep, compose smoke test
```

## 10. Implementation phases (all complete)

| Phase | Scope |
|---|---|
| 1 | Environment inspection, this architecture |
| 2 | Task schema, generator DSL, 100-task dataset with candidates |
| 3 | Testing engine: comparators, harness, adapters, result model |
| 4 | Docker executor, safe mode, image, limit enforcement tests |
| 5 | Static analysis adapters, performance statistics |
| 6 | Human review rubric, blinding, scoring |
| 7 | Database, FastAPI, auth, worker, reports |
| 8 | React dashboard |
| 9 | Test suite, CI, documentation, sample reports from real runs |
