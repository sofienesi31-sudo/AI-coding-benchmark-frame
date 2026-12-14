# AI Coding Benchmark & Automated Code Reviewer

[![CI](https://github.com/sofienesi31-sudo/AI-coding-benchmark-frame/actions/workflows/ci.yml/badge.svg)](https://github.com/sofienesi31-sudo/AI-coding-benchmark-frame/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A reproducible framework for evaluating Python solutions, such as code written
by AI models, the way a careful human evaluator would. It runs hidden and
generated tests in an isolated sandbox, measures performance across input
sizes, runs static analysis, collects **blind** human reviews, and ranks
candidates with a scoring scheme where a solution that fails a critical test can
never outrank a correct one.

> **What this is not:** a claim that any model is good or bad. All 100 tasks and
> 298 candidate solutions in the dataset are **synthetic**, written for this
> benchmark. 163 contain a deliberate functional bug and 34 are deliberately
> inefficient, each with a documented reason, so the evaluator's ability to catch
> known problems can be measured.

<p align="center">
  <img src="docs/screenshots/compare.png" alt="Side-by-side comparison of two candidates: tiers, component scores, code with static-analysis annotations, and aligned test outcomes" width="900">
</p>

## Contents

- [What it does](#what-it-does)
- [Architecture](#architecture)
- [Quick start (Docker Compose)](#quick-start-docker-compose)
- [Local development](#local-development)
- [Usage examples](#usage-examples)
- [Sample results](#sample-results)
- [Testing](#testing)
- [Limitations](#limitations)
- [Documentation](#documentation)

## What it does

| Stage | How | Evidence produced |
|---|---|---|
| Load | Versioned, content-hashed dataset of 100 tasks / 2,105 test cases | dataset version + SHA-256 recorded with every run |
| Validate | `ast.parse`, entry-point check | syntax / structure errors (critical failure, never executed) |
| Execute | One locked-down Docker container per candidate: no network, read-only root, non-root, CPU / memory / pids limits, fork per test | raw outputs, exceptions with type and line, duration, peak memory |
| Test | Public, hidden, boundary, empty, duplicate, negative, large, invalid, unicode, seeded-random and Hypothesis-derived tests; comparison on the **host** | per test: id, input, expected, actual, status, error type, duration |
| Coverage | `sys.monitoring` inside the sandbox | executed / missed lines of the candidate |
| Performance | n = 100 … 100,000, 5 timed repeats + warm-up, separate `tracemalloc` run, outputs verified against the reference | median, min, max, CV per size; fitted growth exponent with R² |
| Static analysis | ruff, mypy, radon, bandit (on the host; code is never imported) | findings with tool, rule, severity, line; complexity and maintainability metrics |
| Human review | 8-criterion rubric (1–5 + justification), blind labels shuffled per reviewer, pairwise A/B with 5 choices | scores, agreement statistics, win rates |
| Score | Tier first (`all_passed` › `partial` › `critical_failure` › `not_evaluable`), then a published weighted composite inside the tier | ranking with a plain-language explanation for every decision |
| Report | JSON, CSV, HTML generated from stored measurements | downloadable, hash-stamped reports |

The dashboard has ten pages: Overview, Tasks, Task detail, Candidates, Results,
Performance, Review workspace, Reports, Dataset management and Settings. It also
has a **side-by-side comparison** of 2–4 candidates (code, tiers, every
component score, and test outcomes aligned row by row).

## Architecture

```mermaid
flowchart LR
    UI[React dashboard<br/>Vite · TS · Tailwind · Recharts]
    subgraph Trusted
        API[FastAPI<br/>auth · roles · validation]
        DB[(PostgreSQL / SQLite)]
        W[Worker]
        SA[Static analysis<br/>ruff · mypy · radon · bandit]
    end
    subgraph Untrusted["Sandbox (per job)"]
        C[[Docker container<br/>--network none · read-only · non-root<br/>cgroup limits · fork per test]]
    end
    UI -- REST /api/v1 --> API
    API <--> DB
    W -- claim queued runs --> DB
    W --> SA
    W -- inputs only, never expected values --> C
    C -- raw outputs + measurements --> W
    W -- compare, score, store --> DB
```

The API **never executes candidate code**. It stores code and queues runs. A
separate worker starts one disposable sandbox container per job and compares
outputs on the host, so hidden expected values never enter the container.
Details: [ARCHITECTURE.md](ARCHITECTURE.md) · [SECURITY.md](SECURITY.md).

```
backend/    Python package `aicb`: dataset compiler, sandbox + harness, engine, analysis,
            perf stats, review, scoring, reports, SQLAlchemy models, FastAPI, worker, CLI
frontend/   React dashboard
dataset/    tasks/*.yaml (source) and compiled/dataset-v1.0.0.json (build output)
reports/samples/   reports produced by a real run
```

## Quick start (Docker Compose)

Requirements: Docker with Compose v2.

```bash
git clone https://github.com/sofienesi31-sudo/AI-coding-benchmark-frame.git
cd AI-coding-benchmark-frame
cp .env.example .env
# Fill in POSTGRES_PASSWORD, AICB_JWT_SECRET and AICB_BOOTSTRAP_ADMIN_PASSWORD.
# python -c "import secrets; print(secrets.token_urlsafe(48))" generates a secret.
# On Linux set DOCKER_GID to the group that owns /var/run/docker.sock.
docker compose up --build
```

Open <http://localhost:8080> and sign in with the bootstrap admin from `.env`.
Then go to **Results → New benchmark run**. The API docs are at
<http://localhost:8000/api/docs>.

Services: `db` (PostgreSQL 16), `api` (FastAPI, no Docker access), `worker`
(starts sandbox containers through the Docker socket, see the
[security note](SECURITY.md#6-deployment-notes-and-limitations)), `web` (nginx
serving the dashboard and proxying `/api`), and `sandbox-image` (builds
`aicb-sandbox:latest`, then exits). Every service runs as non-root with a
read-only filesystem and all capabilities dropped.

Without Docker access for the worker, set `AICB_EXECUTION_MODE=safe`. Nothing is
executed in that mode, candidates are reported as `not_evaluable`, and static
analysis still runs.

## Local development

```bash
cd backend
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
aicb sandbox build          # docker build -t aicb-sandbox:latest
aicb db init                # SQLite; prints a one-time admin password in development
aicb serve                  # API on http://127.0.0.1:8000
aicb worker                 # in a second terminal

cd ../frontend && npm ci && npm run dev    # http://localhost:5173
```

## Usage examples

**Evaluate one task from the command line** (no database needed):

```console
$ aicb evaluate --task TASK-001
#1 hash-map          tier=all_passed        tests=22/22  composite=97.34
#2 brute-force       tier=all_passed        tests=22/22  composite=78.1
     performance: 12.1/100 (weight 0.15)
#3 prebuilt-map      tier=critical_failure  tests=20/22  composite=92.36
     Tier critical_failure: 1 critical test(s) failed: self-pair-trap.
#4 sort-two-pointer  tier=critical_failure  tests=3/22   composite=36.24
     performance: no score (outputs differ from the reference on a workload; timings are not comparable)
```

(Abridged from a real run. Each candidate also prints every component score and
what was missing.) `prebuilt-map` has a higher composite than `brute-force`,
but it fails a critical hidden test (it pairs an element with itself), so it
ranks below every candidate that passes all tests.

**REST API:**

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"admin@example.com","password":"..."}' | jq -r .access_token)

# queue a run (the worker executes it in the sandbox)
curl -s -X POST localhost:8000/api/v1/benchmark/run -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"task_keys":["TASK-001"],"perf_sizes":[100,1000,10000]}'

# ranked results, a 2-way comparison, and an HTML report
curl -s "localhost:8000/api/v1/results?run_id=$RUN" -H "Authorization: Bearer $TOKEN"
curl -s "localhost:8000/api/v1/results/compare?ids=$A,$B" -H "Authorization: Bearer $TOKEN"
curl -s -X POST localhost:8000/api/v1/reports -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d "{\"run_id\":\"$RUN\",\"format\":\"html\"}"
```

**Submit your own candidate** (for example a model's answer) with
`POST /api/v1/solutions` (`task_key`, `candidate_key`, `code`, optional
`source`). It is stored, structure-checked, never executed by the API, and
evaluated in the next run.

## Sample results

Produced by a real run on the Docker Compose stack (PostgreSQL, Docker
sandbox, dataset v1.0.0): 10 tasks (2 per category), 31 candidates plus
references, performance at n = 100 / 1,000 / 10,000 with 5 repeats each.
Wall time was 3 min 49 s on a laptop (Docker Desktop / WSL2). Reports:
[JSON](reports/samples/sample-run.json) · [CSV](reports/samples/sample-run.csv) ·
[HTML](reports/samples/sample-run.html). This run has no human reviews, so the
human-review component is reported as missing, not estimated.

| Candidate kind (dataset label) | Candidates | all_passed | critical_failure |
|---|---:|---:|---:|
| correct | 10 | 10 | 0 |
| inefficient | 6 | 6 | 0 |
| edge_case_bug | 8 | 0 | 8 |
| incorrect_assumption | 6 | 0 | 6 |
| poor_error_handling | 1 | 0 | 1 |

All 15 functionally flawed candidates in this run were caught by at least one
critical test. The 6 inefficient candidates pass every test but are separated
by the performance evidence:

| Task | Candidate | Fitted time exponent k | Performance score | Correct candidate's k |
|---|---|---:|---:|---:|
| TASK-001 | brute-force | 1.96 | 19.3 | 0.86 |
| TASK-002 | all-pairs | 1.60 | 6.4 | 0.88 |
| TASK-032 | count-in-key | 1.75 | 30.3 | 0.89 |
| TASK-089 | quadratic | 1.95 | 9.9 | 0.81 |
| TASK-090 | all-pairs | 2.13 | 0.0 | 0.96 |

Exponents are least-squares fits of log(time) on log(n) over the measured
sizes. They describe this run on this machine and are not a proof of
complexity. The remaining inefficient candidate (TASK-080 `per-key-scan`, k ≈ 0.98,
performance 46.4) shows that a constant-factor slowdown is caught only through
the time ratio, not through growth.

Four flawed candidates (TASK-001, 002, 089, 090) have a **higher composite** than an inefficient but
correct one on the same task. For example, TASK-002 `zero-init` scores 95.2
against `all-pairs` at 79.3, yet ranks below it because it fails a critical
test. This is the tier rule working as intended.

| | |
|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Results](docs/screenshots/results.png) |
| **Overview**: dataset, latest run, tiers by candidate kind | **Results**: filters, tier-first ranking, compare selection |
| ![Evaluation detail](docs/screenshots/evaluation.png) | ![Performance](docs/screenshots/performance.png) |
| **Evaluation**: code, failing tests, why this ranking, static analysis, performance, limitations | **Performance**: log-log time and memory per candidate, growth fits with caveats |
| ![Blind review](docs/screenshots/review.png) | ![Compare](docs/screenshots/compare.png) |
| **Blind review**: shuffled labels, 8-criterion rubric with required justifications | **Compare**: side-by-side scores, annotated code, aligned test outcomes |

## Testing

```bash
cd backend
pytest -m "not slow"   # 185 tests: unit, API + DB, and Docker sandbox tests
pytest -m slow         # known-bug detection: all 298 candidates through the sandbox
```

| Area | Examples of what is asserted |
|---|---|
| Sandbox security (real Docker) | no network; planted host secrets invisible; read-only root; `/tmp` noexec; non-root; infinite loop → per-test timeout and later tests still run; 2 GB allocation contained; fork bomb bounded; no leftover containers |
| Engine | correct candidates pass and flawed candidates fail in every category; syntax errors and missing entry points are critical; growth of a quadratic candidate exceeds the linear one; perf outputs verified |
| Scoring | a failing candidate with a higher composite still ranks below a correct one; renormalization over missing components; explanations for every decision |
| Dataset | ≥ 100 tasks, unique ids and slugs, compiled artifact matches sources and hashes, perf inputs reproducible from their SHA-256 |
| Review | rubric validation, blinding is a per-reviewer permutation that ignores input order, pairwise schedule covers each pair once with orientation enforced |
| API + DB | auth, throttling, role restrictions, hidden-test redaction, pagination, structured errors, idempotent import with conflict detection, unique constraints, reports consistent with stored results (SQLite locally, PostgreSQL in CI) |

CI (GitHub Actions) runs ruff, mypy, the tests on SQLite and PostgreSQL, the full
known-bug sweep, the frontend build, and a Docker Compose smoke test that runs a
real benchmark through the web proxy.

## Limitations

- **Passing tests is not proof of correctness**: it is evidence on the tested inputs.
- Expected values for generated tests come from the reference implementation
  (differential testing). A bug shared with the reference would go unnoticed.
- Timings depend on the machine; compare candidates only within one run. Growth
  exponents describe measured sizes; they are not a proof of Big-O.
- `tracemalloc` measures Python allocations only; coverage is line coverage only.
- Containers share the host kernel, and the worker's Docker access is
  root-equivalent on its host. See [SECURITY.md](SECURITY.md) for the hardening
  options (dedicated host, rootless Docker, gVisor).
- All candidates are synthetic. Detection rates describe this dataset, not any
  real model.
- The dataset, hidden tests included, is public in this repository. Tests are
  hidden from candidates at evaluation time, but a model trained on this repository
  could have seen them, so this is not a contamination-proof benchmark.

## Documentation

| | |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | components, sandbox protocol, data model, execution modes |
| [METHODOLOGY.md](METHODOLOGY.md) | dataset, test design, performance statistics, rubric, blinding, every scoring formula, limitations |
| [SECURITY.md](SECURITY.md) | threat model, sandbox controls and the tests that check them, API security, known limitations |
| [CONTRIBUTING.md](CONTRIBUTING.md) | development setup, checks, how to add tasks |

## License

[MIT](LICENSE)
