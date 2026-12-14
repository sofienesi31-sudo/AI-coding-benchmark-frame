# Security

This project executes **untrusted code** (candidate solutions). This document
states what is protected, how, what is tested, and what is **not** guaranteed.
Read the limitations before exposing a deployment to untrusted users.

## 1. Threat model

| Asset | Threat |
|---|---|
| Host machine and other containers | candidate code escaping or abusing resources (CPU, memory, processes, disk) |
| Secrets (JWT secret, database credentials, cloud keys) | candidate code reading the environment or files |
| Network | candidate code exfiltrating data or attacking other hosts |
| Hidden tests | candidate code reading expected values to fake a pass |
| Review blinding | reviewers learning which candidate is which |
| The API | unauthenticated access, privilege escalation, injection |

## 2. Where code runs

| Component | Executes candidate code? |
|---|---|
| FastAPI application | **Never.** It validates and stores code and enqueues runs. It has no Docker access. |
| Static analysis (worker) | **Never.** ruff, mypy, radon and bandit read a temporary copy of the source as text. |
| Sandbox container (started by the worker) | **Yes**, and only there. |

Python's `eval`/`exec` and restricted builtins are **not** used as a security
boundary anywhere. Isolation comes from the container and the kernel.

## 3. Sandbox controls

One disposable container per candidate job (`backend/src/aicb/sandbox/executors.py`):

| Control | Setting |
|---|---|
| Network | `--network none` |
| Filesystem | `--read-only` root filesystem; `/tmp` is a size-limited `tmpfs` mounted `noexec,nosuid,nodev` |
| User | non-root `10001:10001`; image files owned by root and read-only |
| Privileges | `--cap-drop ALL`, `--security-opt no-new-privileges` |
| Memory | `--memory` and `--memory-swap` equal (no swap), default 512 MB per container |
| CPU | `--cpus 1` |
| Processes | `--pids-limit 64`; `nofile` limit 256; core dumps disabled |
| IPC | `--ipc none` |
| Environment | **nothing is forwarded**: no `-e`, `--env-file` or volume mounts. The Docker CLI itself runs with a minimal allow-listed environment. |
| Time | per test: wall-clock timeout plus `RLIMIT_CPU`; per job: a host-side budget, after which the container is killed and removed |
| Per-test memory | `RLIMIT_AS` in each forked test process (default 256 MB) |
| Cleanup | `--rm`, plus forced `docker kill` / `docker rm -f` on timeout |
| Optional | `AICB_SANDBOX_RUNTIME=runsc` runs containers under gVisor for a user-space kernel boundary |

Expected values never enter the container. The harness returns raw outputs and
the host compares them, so a candidate cannot read the answers from memory.

**Safe mode** (`AICB_EXECUTION_MODE=safe`) never runs candidate code. Tests are
reported as `skipped`, candidates as `not_evaluable`, and static analysis still
runs. Use it on machines without Docker or for public demos.

`unsafe-local` mode runs the harness in a plain subprocess for harness
development only. It is **not a sandbox** and is refused when
`AICB_ENV=production`.

## 4. What is tested

`backend/tests/test_sandbox_docker.py` runs hostile code in the real sandbox and
asserts that:

* outbound network connections fail;
* host environment variables (e.g. a planted `AICB_JWT_SECRET`) are not visible;
* writes outside `/tmp` fail, and files in `/tmp` cannot be executed;
* the process runs as non-root;
* an infinite loop times out that test only, and the next test still runs;
* a 2 GB allocation is contained as `memory_error`/`crashed`, and the next test still runs;
* a fork bomb is bounded by the pids limit;
* `sys.exit`, import-time exceptions and forged protocol output on stdout are
  reported as candidate failures, not harness failures;
* no sandbox container is left behind.

`backend/tests/test_security_config.py` checks the Docker command line flags,
that the Docker CLI environment carries no secrets, that safe mode never
executes, and that production refuses weak or unsafe configuration.

## 5. API security

* **Authentication:** JWT (HS256) bearer tokens with expiry. In production a
  secret of at least 32 characters is required (startup fails otherwise).
  Passwords are hashed with scrypt (n=2¹⁴, r=8, p=1) and a per-user salt.
* **Login throttling:** after 10 failed attempts for one email within 15 minutes,
  logins return `429`.
* **Authorization:** roles `admin`, `reviewer`, `viewer`.
  * Reviewers are refused (`403`) on solution and result endpoints, so they
    cannot unblind candidates. The review workspace returns only shuffled
    labels and code.
  * Hidden-test inputs, expected values and actual outputs are returned to
    admins only.
  * Only admins submit code, queue runs, manage users, datasets and settings.
* **Validation:** Pydantic models on every request, size limit on submitted code
  (100 kB default), strict key formats, a filename allow-list regex for dataset
  imports (no path traversal), structured error bodies (`{"error": {code,
  message, details}}`) with no stack traces.
* **Headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`; report downloads carry a restrictive
  Content-Security-Policy. The nginx front end adds a CSP for the dashboard.
* **CORS:** explicit origins only; `*` is refused in production.
* **Database:** SQLAlchemy ORM with bound parameters; no string-built SQL.

## 6. Deployment notes and limitations

* **The worker needs the Docker daemon.** Access to the Docker socket is
  root-equivalent on that host. In `docker-compose.yml` only the worker mounts it;
  the API and web containers do not. For stronger separation:
  * run the worker on a dedicated machine or VM used only for evaluation;
  * use rootless Docker, or point `DOCKER_HOST` at a separate daemon;
  * use gVisor (`AICB_SANDBOX_RUNTIME=runsc`).
* **Containers share the host kernel.** A kernel or container-runtime
  vulnerability could allow an escape. gVisor or a VM-based runtime reduces this.
* **Timing forgery.** Candidate code runs in the same process tree as the
  harness inside the container. A malicious candidate cannot see expected values,
  but it could tamper with its own timing measurements. The container wall-clock
  time is recorded as a cross-check.
* **Resource exhaustion of the host** is bounded per container, but the number
  of concurrent jobs is bounded only by the number of workers you run.
* **In-memory login throttling** is per API process; put a rate-limiting proxy
  in front of a multi-process deployment.
* Bootstrap credentials come from environment variables. Change the admin
  password after first login, and never commit `.env`.

## 7. Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's
**private vulnerability reporting** on this repository (Security → Report a
vulnerability) and include a proof of concept if you can.
