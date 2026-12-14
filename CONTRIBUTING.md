# Contributing

Thanks for helping improve the benchmark. The two most valuable contributions
are **new tasks** and **sharper tests for existing tasks**. Both are judged by
the same standard: does the change make the evidence more trustworthy?

## Development setup

```bash
# Backend (Python 3.12+)
cd backend
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
aicb sandbox build                                  # builds aicb-sandbox:latest (needs Docker)

# Frontend (Node 22)
cd ../frontend
npm ci
npm run dev                                         # http://localhost:5173, proxies /api to :8000
```

Run the API and a worker in two terminals:

```bash
cd backend
aicb db init        # SQLite by default; prints a one-time admin password in development
aicb serve          # http://127.0.0.1:8000/api/docs
aicb worker         # executes queued runs in the sandbox
```

## Checks (CI runs all of these)

```bash
cd backend
ruff check src tests && ruff format --check src tests
mypy src
pytest -m "not slow"     # unit, API, DB and Docker sandbox tests (Docker tests skip without Docker)
pytest -m slow           # known-bug detection over all 298 candidates

cd ../frontend
npm run build            # tsc + vite
```

## Adding a task

1. Add an entry to the right file in `dataset/tasks/` (see `TASK-001` in
   `a1_arrays.yaml` for a complete example). Required: metadata, specs,
   constraints, expected behaviour, **known failure patterns**, a reference
   implementation, public examples, hidden tests, and candidates.
2. **Hidden tests should target the failure patterns.** Mark the tests that
   cover the core contract `critical: true`. Tag every test (`empty`,
   `boundary`, `duplicates`, `negative`, `large`, `invalid`, `unicode`, …).
3. Add **generated tests** (`generated:` with the DSL or a named generator, and
   a fixed seed) and, where complexity matters, a `performance:` block with at
   least three sizes.
4. Candidates: at least one `correct`, plus flawed ones that each exhibit one
   documented flaw. Every candidate needs a `rationale` (why it exists) and an
   `expected_outcome`. All candidates must be written for this project. **Do not
   paste code from other benchmarks, and do not label code as the output of a
   real model unless it is, with its source recorded.**
5. Validate, verify and rebuild:

   ```bash
   aicb dataset validate                      # schema only, nothing runs
   aicb -v dataset verify-candidates --only TASK-123   # flawed candidates must fail, correct ones pass
   aicb dataset build --version 1.1.0         # new version; never rewrite a published version
   ```

   The build runs the reference in the sandbox and **fails if it disagrees with
   any authored expected value**. Fix the test or the reference; do not
   loosen the comparison to make it pass.

## Changing scoring or methodology

Scoring weights and formulas are part of the published method. If you change
them, bump `ScoringConfig.version`, update `METHODOLOGY.md` in the same pull
request, and explain why in the description. Never change how results are
computed so that a specific candidate ranks differently.

## Pull requests

* Keep each PR to one concern; include tests for behaviour changes.
* Security-relevant changes (sandbox flags, harness, auth) need a test in
  `tests/test_sandbox_docker.py` or `tests/test_security_config.py`.
* Report vulnerabilities privately (see `SECURITY.md`), not in issues.
