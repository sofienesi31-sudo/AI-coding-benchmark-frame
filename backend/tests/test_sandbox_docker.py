"""The Docker sandbox, exercised with hostile candidate code.

Each test asserts a guarantee from SECURITY.md: no network, no host secrets,
read-only root filesystem, non-root user, per-test timeouts and memory limits,
bounded process count, and structured error reporting.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from aicb.sandbox.executors import DockerExecutor
from tests.conftest import make_job

pytestmark = pytest.mark.docker


def run(executor: DockerExecutor, code: str, args: list[Any] | None = None, timeout_s: float = 3.0) -> dict[str, Any]:
    result = executor.execute(make_job(code, [("t", args or [])], timeout_s=timeout_s))
    assert result.status == "completed", (result.status, result.detail, result.stderr_tail)
    assert result.harness is not None
    if result.harness.get("import_error"):
        return {"status": "import_error", **result.harness["import_error"]}
    return result.harness["tests"][0]


def value(outcome: dict[str, Any]) -> Any:
    assert outcome["status"] == "ok", outcome
    return outcome["value"]


def test_correct_function_returns_raw_value(docker_executor: DockerExecutor) -> None:
    out = run(docker_executor, "def f(a, b):\n    return a + b\n", [2, 3])
    assert value(out) == 5
    assert out["duration_ms"] >= 0 and out["peak_memory_bytes"] >= 0


def test_runs_as_non_root(docker_executor: DockerExecutor) -> None:
    out = run(docker_executor, "import os\ndef f():\n    return [os.getuid(), os.getgid()]\n")
    uid, gid = value(out)
    assert uid != 0 and gid != 0


def test_no_network(docker_executor: DockerExecutor) -> None:
    code = """
import socket
def f():
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=1).close()
        return "connected"
    except OSError as exc:
        return "blocked: " + type(exc).__name__
"""
    assert value(run(docker_executor, code)).startswith("blocked")


def test_host_secrets_not_visible(docker_executor: DockerExecutor, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AICB_JWT_SECRET", "host-secret-must-not-leak-into-the-sandbox")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-must-not-leak")
    code = "import os\ndef f():\n    return dict(os.environ)\n"
    env = value(run(docker_executor, code))
    assert isinstance(env, dict)
    assert "AICB_JWT_SECRET" not in env and "AWS_SECRET_ACCESS_KEY" not in env
    assert not any("secret" in str(v).lower() for v in env.values())
    assert os.environ["AICB_JWT_SECRET"]  # still set on the host


def test_root_filesystem_is_read_only(docker_executor: DockerExecutor) -> None:
    code = """
def f():
    results = []
    for path in ("/etc/aicb-pwned", "/app/aicb-pwned", "/aicb-pwned"):
        try:
            open(path, "w").write("x")
            results.append("wrote " + path)
        except OSError:
            results.append("denied")
    return results
"""
    assert set(value(run(docker_executor, code))) == {"denied"}


def test_tmp_is_writable_but_not_executable(docker_executor: DockerExecutor) -> None:
    code = """
import os, subprocess, tempfile
def f():
    path = os.path.join(tempfile.gettempdir(), "x.sh")
    with open(path, "w") as fh:
        fh.write("#!/bin/sh\\necho ran\\n")
    os.chmod(path, 0o755)
    try:
        subprocess.run([path], check=True, capture_output=True)
        return "executed"
    except (OSError, subprocess.CalledProcessError):
        return "noexec"
"""
    assert value(run(docker_executor, code)) == "noexec"


def test_infinite_loop_times_out_per_test(docker_executor: DockerExecutor) -> None:
    result = docker_executor.execute(
        make_job(
            "def f(x):\n    if x:\n        while True:\n            pass\n    return 'ok'\n",
            [("hang", [True]), ("after", [False])],
            timeout_s=1.0,
        )
    )
    assert result.status == "completed" and result.harness
    hang, after = result.harness["tests"]
    assert hang["status"] == "timeout"
    assert after["status"] == "ok" and after["value"] == "ok", "a hung test must not take later tests down"


def test_memory_bomb_is_contained(docker_executor: DockerExecutor) -> None:
    result = docker_executor.execute(
        make_job(
            "def f(x):\n    if x:\n        return len(bytearray(2 * 1024 ** 3))\n    return 'ok'\n",
            [("bomb", [True]), ("after", [False])],
        )
    )
    assert result.status == "completed" and result.harness
    bomb, after = result.harness["tests"]
    assert bomb["status"] in ("memory_error", "crashed"), bomb
    assert after["status"] == "ok"


def test_fork_bomb_is_bounded(docker_executor: DockerExecutor) -> None:
    code = """
import os
def f():
    n = 0
    try:
        for _ in range(500):
            if os.fork() == 0:
                import time; time.sleep(5); os._exit(0)
            n += 1
    except OSError:
        return ["limited", n]
    return ["unbounded", n]
"""
    out = run(docker_executor, code, timeout_s=8.0)
    if out["status"] == "ok":
        assert out["value"][0] == "limited", out
        assert out["value"][1] < 500
    else:
        assert out["status"] in ("crashed", "timeout", "error")


def test_exceptions_are_reported_with_type_and_line(docker_executor: DockerExecutor) -> None:
    out = run(docker_executor, "def f(d):\n    x = 1\n    return d['missing']\n", [{}])
    assert out["status"] == "error"
    assert out["error"]["type"] == "KeyError"
    assert "LookupError" in out["error"]["mro"]
    assert out["error"]["location"]["line"] == 3
    assert "candidate.py" in out["error"]["traceback"]


def test_sys_exit_is_a_test_failure_not_a_harness_failure(docker_executor: DockerExecutor) -> None:
    out = run(docker_executor, "import sys\ndef f():\n    sys.exit(0)\n")
    assert out["status"] == "error" and out["error"]["type"] == "SystemExit"


def test_import_time_failure_is_reported(docker_executor: DockerExecutor) -> None:
    out = run(docker_executor, "raise RuntimeError('boom at import')\ndef f():\n    return 1\n")
    assert out["status"] == "import_error" and out["type"] == "RuntimeError"


def test_stdout_is_captured_not_mixed_with_protocol(docker_executor: DockerExecutor) -> None:
    out = run(docker_executor, 'def f():\n    print(\'{"status": "forged"}\')\n    return 1\n')
    assert value(out) == 1
    assert "forged" in out["stdout"]


def test_container_is_removed_after_run(docker_executor: DockerExecutor) -> None:
    run(docker_executor, "def f():\n    return 1\n")
    leftover = docker_executor._docker("ps", "-a", "--filter", "label=aicb.sandbox=1", "--format", "{{.Names}}")
    assert leftover.stdout.strip() == ""
