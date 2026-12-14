"""Executors run a harness job somewhere other than the API process.

* :class:`DockerExecutor` - the default; one disposable, locked-down container per job.
* :class:`SafeModeExecutor` - executes nothing; every test is reported as skipped.
* :class:`UnsafeLocalExecutor` - plain subprocess on the host. **Not a sandbox.** For
  developing the harness with repo-owned code only; refused in production.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import subprocess
import sys
import tempfile
import time
import uuid
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from aicb.config import HARNESS_DIR, Settings, get_settings

log = logging.getLogger(__name__)

HARNESS_PROTOCOL = 1
SANDBOX_UID = "10001:10001"


class HarnessTest(BaseModel):
    id: str
    args: Any
    kwargs: Any = Field(default_factory=dict)
    timeout_s: float


class HarnessWorkload(BaseModel):
    id: str
    args: Any
    kwargs: Any = Field(default_factory=dict)
    repeats: int
    timeout_s: float


class ExecutionJob(BaseModel):
    candidate_code: str
    invocation: dict[str, Any]
    tests: list[HarnessTest] = Field(default_factory=list)
    perf: list[HarnessWorkload] = Field(default_factory=list)
    memory_mb: int = 256
    collect_coverage: bool = True

    def payload(self) -> dict[str, Any]:
        return {
            "protocol": HARNESS_PROTOCOL,
            "candidate_code": self.candidate_code,
            "invocation": self.invocation,
            "tests": [t.model_dump() for t in self.tests],
            "perf": [w.model_dump() for w in self.perf],
            "limits": {"memory_mb": self.memory_mb},
            "collect_coverage": self.collect_coverage,
        }

    def time_budget_s(self) -> float:
        # Each test/workload has its own limit inside the harness; the container
        # budget is their sum plus start-up overhead.
        return sum(t.timeout_s + 0.25 for t in self.tests) + sum(w.timeout_s + 0.5 for w in self.perf) + 20.0


class ExecutionResult(BaseModel):
    status: Literal["completed", "skipped", "sandbox_error", "timeout"]
    executor: str
    detail: str | None = None
    harness: dict[str, Any] | None = None
    wall_time_ms: float = 0.0
    exit_code: int | None = None
    stderr_tail: str = ""
    environment: dict[str, Any] = Field(default_factory=dict)


class Executor(Protocol):
    name: str
    executes_code: bool

    def availability(self) -> tuple[bool, str]: ...

    def execute(self, job: ExecutionJob) -> ExecutionResult: ...


def _parse_harness_output(stdout: bytes) -> dict[str, Any] | None:
    try:
        data = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("protocol") != HARNESS_PROTOCOL:
        return None
    return data


def _cli_env() -> dict[str, str]:
    """Environment for the docker CLI process itself (never forwarded into containers)."""
    keep = {
        "PATH",
        "SYSTEMROOT",
        "SystemRoot",
        "WINDIR",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "ProgramFiles",
        "TEMP",
        "TMP",
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_CERT_PATH",
        "DOCKER_TLS_VERIFY",
        "XDG_RUNTIME_DIR",
    }
    return {k: v for k, v in os.environ.items() if k in keep}


class DockerExecutor:
    name = "docker"
    executes_code = True

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def _docker(self, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.settings.docker_binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_cli_env(),
            check=False,
        )

    def availability(self) -> tuple[bool, str]:
        try:
            version = self._docker("version", "--format", "{{.Server.Version}}", timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"docker CLI unavailable: {exc}"
        if version.returncode != 0:
            return False, f"docker daemon unreachable: {version.stderr.strip()[:300]}"
        image = self._docker("image", "inspect", self.settings.sandbox_image, "--format", "{{.Id}}")
        if image.returncode != 0:
            return False, (
                f"sandbox image {self.settings.sandbox_image!r} not found; build it with `aicb sandbox build`"
            )
        return True, f"docker {version.stdout.strip()}, image {image.stdout.strip()[:19]}"

    def run_command(self, container_name: str) -> list[str]:
        s = self.settings
        cmd = [
            s.docker_binary,
            "run",
            "--rm",
            "-i",
            "--name",
            container_name,
            "--label",
            "aicb.sandbox=1",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            f"/tmp:rw,nosuid,nodev,noexec,size={s.sandbox_tmpfs_mb}m",
            "--memory",
            f"{s.sandbox_memory_mb}m",
            "--memory-swap",
            f"{s.sandbox_memory_mb}m",
            "--cpus",
            str(s.sandbox_cpus),
            "--pids-limit",
            str(s.sandbox_pids_limit),
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            SANDBOX_UID,
            "--ipc",
            "none",
            "--hostname",
            "sandbox",
            "--ulimit",
            "nofile=256:256",
            "--ulimit",
            "core=0",
        ]
        if s.sandbox_runtime:
            cmd += ["--runtime", s.sandbox_runtime]
        cmd.append(s.sandbox_image)
        return cmd

    def environment(self) -> dict[str, Any]:
        s = self.settings
        return {
            "executor": self.name,
            "image": s.sandbox_image,
            "runtime": s.sandbox_runtime or "default (runc)",
            "memory_mb": s.sandbox_memory_mb,
            "cpus": s.sandbox_cpus,
            "pids_limit": s.sandbox_pids_limit,
            "network": "none",
            "read_only_rootfs": True,
            "user": SANDBOX_UID,
        }

    def _force_remove(self, name: str) -> None:
        for args in (("kill", name), ("rm", "-f", name)):
            try:
                self._docker(*args, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                log.warning("could not %s sandbox container %s", args[0], name)

    def execute(self, job: ExecutionJob) -> ExecutionResult:
        name = f"aicb-{uuid.uuid4().hex[:16]}"
        budget = min(job.time_budget_s(), self.settings.sandbox_max_wall_s)
        payload = json.dumps(job.payload()).encode("utf-8")
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                self.run_command(name),
                input=payload,
                capture_output=True,
                timeout=budget,
                env=_cli_env(),
                check=False,
            )
        except subprocess.TimeoutExpired:
            self._force_remove(name)
            return ExecutionResult(
                status="timeout",
                executor=self.name,
                detail=f"container exceeded its wall-clock budget of {budget:.1f}s and was killed",
                wall_time_ms=(time.perf_counter() - started) * 1000,
                environment=self.environment(),
            )
        except OSError as exc:
            return ExecutionResult(
                status="sandbox_error",
                executor=self.name,
                detail=f"could not start docker: {exc}",
                environment=self.environment(),
            )
        wall_ms = (time.perf_counter() - started) * 1000
        harness = _parse_harness_output(proc.stdout)
        stderr_tail = proc.stderr.decode("utf-8", "replace")[-2000:]
        if harness is None:
            detail = f"harness produced no valid result (exit code {proc.returncode})"
            if proc.returncode == 137:
                detail += "; container was killed (SIGKILL), most likely by the memory limit"
            return ExecutionResult(
                status="sandbox_error",
                executor=self.name,
                detail=detail,
                wall_time_ms=wall_ms,
                exit_code=proc.returncode,
                stderr_tail=stderr_tail,
                environment=self.environment(),
            )
        return ExecutionResult(
            status="completed",
            executor=self.name,
            harness=harness,
            wall_time_ms=wall_ms,
            exit_code=proc.returncode,
            stderr_tail=stderr_tail,
            environment=self.environment(),
        )


class SafeModeExecutor:
    """Never executes candidate code. Used when Docker is unavailable."""

    name = "safe"
    executes_code = False

    def availability(self) -> tuple[bool, str]:
        return True, "safe mode: candidate code is never executed"

    def execute(self, job: ExecutionJob) -> ExecutionResult:
        return ExecutionResult(
            status="skipped",
            executor=self.name,
            detail=(
                "Execution skipped: safe mode does not run untrusted code. Functional and "
                "performance results are unavailable; static analysis still ran."
            ),
            environment={"executor": self.name},
        )


class UnsafeLocalExecutor:
    """Runs the harness in a plain host subprocess. NOT ISOLATED. Development only."""

    name = "unsafe-local"
    executes_code = True

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if self.settings.env == "production":
            raise RuntimeError("unsafe-local execution is refused in production")

    def availability(self) -> tuple[bool, str]:
        return True, "UNSAFE: candidate code runs on the host without isolation"

    def execute(self, job: ExecutionJob) -> ExecutionResult:
        log.warning("executing candidate code WITHOUT a sandbox (unsafe-local mode)")
        env = {k: v for k, v in os.environ.items() if k in {"SYSTEMROOT", "SystemRoot", "PATH"}}
        env["PYTHONHASHSEED"] = "0"
        payload = json.dumps(job.payload()).encode("utf-8")
        budget = min(job.time_budget_s(), self.settings.sandbox_max_wall_s)
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="aicb-local-") as workdir:
            try:
                proc = subprocess.run(
                    [sys.executable, "-I", "-B", str(HARNESS_DIR / "aicb_harness.py")],
                    input=payload,
                    capture_output=True,
                    timeout=budget,
                    env=env,
                    cwd=workdir,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return ExecutionResult(
                    status="timeout",
                    executor=self.name,
                    detail=f"harness exceeded {budget:.1f}s",
                    environment=self.environment(),
                )
        wall_ms = (time.perf_counter() - started) * 1000
        harness = _parse_harness_output(proc.stdout)
        if harness is None:
            return ExecutionResult(
                status="sandbox_error",
                executor=self.name,
                detail=f"harness produced no valid result (exit code {proc.returncode})",
                wall_time_ms=wall_ms,
                exit_code=proc.returncode,
                stderr_tail=proc.stderr.decode("utf-8", "replace")[-2000:],
                environment=self.environment(),
            )
        return ExecutionResult(
            status="completed",
            executor=self.name,
            harness=harness,
            wall_time_ms=wall_ms,
            exit_code=proc.returncode,
            environment=self.environment(),
        )

    def environment(self) -> dict[str, Any]:
        return {
            "executor": self.name,
            "isolated": False,
            "platform": platform.platform(),
            "python": sys.version.split()[0],
        }


def get_executor(mode: str | None = None, settings: Settings | None = None) -> Executor:
    settings = settings or get_settings()
    mode = mode or settings.execution_mode
    if mode == "docker":
        return DockerExecutor(settings)
    if mode == "safe":
        return SafeModeExecutor()
    if mode == "unsafe-local":
        return UnsafeLocalExecutor(settings)
    raise ValueError(f"unknown execution mode {mode!r}")
